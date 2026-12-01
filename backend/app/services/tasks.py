"""Durable, resumable local jobs. Cancellation is cooperative at stage boundaries.

An in-flight provider request may finish before cancellation takes effect. Its
usage is still recorded; cancelled text is never published as a final result.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from app.core import request_context
from app.repositories import workspace_repository as store
from app.schemas.requests import AcademicWriteRequest, GenerateRequest
from app.services import digital_governance, document_ast, genre_pack, pipeline, workspace

logger = logging.getLogger("logicwriter.tasks")
# 执行器与并发闸门：小范围内测按 8 人同时提交设计；真实模型调用的并发
# 由 llm_max_concurrency（信号量）把守，超出的任务在队列里等待而非拒绝。
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="logicwriter-task")
_lock = threading.RLock()
_controls: dict[str, threading.Event] = {}
MAX_ACTIVE_TASKS = 8
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


class Cancelled(Exception):
    pass


def _record(task_id: str) -> dict:
    record = store.get("tasks", task_id)
    if not record:
        raise KeyError(task_id)
    return record


def view(task_id: str, after: int = 0) -> dict:
    record = _record(task_id)
    payload = dict(record["payload"])
    payload["events"] = [event for event in payload.get("events", []) if event["sequence"] > after]
    return {**payload, "id": task_id, "revision": record["revision"]}


def recent() -> list[dict]:
    return [{key: value for key, value in view(record["id"]).items() if key not in {"events", "result", "completed", "payload"}}
            for record in store.list_records("tasks", limit=5)]


def _update(task_id: str, **fields) -> dict:
    with _lock:
        record = _record(task_id)
        payload = {**record["payload"], **fields}
        store.put("tasks", task_id, payload, record["revision"])
        return payload


def _publish(task_id: str, event: str, data: dict, **fields) -> None:
    with _lock:
        payload = _record(task_id)["payload"]
        events = payload.get("events", [])
        events.append({"sequence": len(events) + 1, "event": event, "data": data})
        _update(task_id, events=events, **fields)


def create(kind: str, payload: dict) -> dict:
    req = GenerateRequest(**payload) if kind == "single" else AcademicWriteRequest(**payload)
    pack = genre_pack.load_pack(req.document_type)
    digital_governance.apply(pack, req.writing_skill.model_dump(mode='json') if req.writing_skill else None, req.topic, enforce=True)
    if kind == "single" and req.section not in genre_pack.structure(pack):
        raise ValueError("章节不属于当前文体。")
    if kind == "multi" and not any(name in genre_pack.structure(pack) for name in req.sections):
        raise ValueError("没有可生成的有效章节。")
    user_id = request_context.require_user_id()
    with _lock:
        if len(_controls) >= MAX_ACTIVE_TASKS:
            raise ValueError("已有多个写作任务，请等待或取消后再提交。")
        task_id = workspace.new_id()
        store.put("tasks", task_id, {"kind": kind, "payload": req.model_dump(), "status": "queued", "stage": "等待执行",
                                     "events": [], "completed": {}, "started_at": store.now(), "elapsed_seconds": 0},
                  user_id=user_id)
        flag = threading.Event()
        _controls[task_id] = flag
        _executor.submit(_run, task_id, flag)
    return {"id": task_id, "status": "queued"}


def cancel(task_id: str) -> dict:
    with _lock:
        payload = _record(task_id)["payload"]
        if payload["status"] in TERMINAL:
            return view(task_id)
        flag = _controls.get(task_id)
        if flag:
            flag.set()
        _update(task_id, status="cancel_requested", stage="正在停止；当前模型调用可能仍需结束，已完成章节会保留")
    return view(task_id)


def resume(task_id: str) -> dict:
    with _lock:
        if len(_controls) >= MAX_ACTIVE_TASKS:
            raise ValueError("已有多个写作任务，请等待当前调用结束后再继续。")
        payload = _record(task_id)["payload"]
        if payload["status"] not in {"failed", "cancelled", "interrupted"}:
            raise ValueError("仅失败、已取消或服务中断的任务可以继续。")
        flag = threading.Event()
        _controls[task_id] = flag
        _update(task_id, status="queued", error=None, stage="从已完成章节继续")
        _executor.submit(_run, task_id, flag)
    return {"id": task_id, "status": "queued"}


def recover_interruptions() -> None:
    """启动时的系统级恢复：跨用户扫描非终态任务并标记中断。

    必须在 auth_service.ensure_bootstrap() 之后调用（存量任务已认领归属）。
    """
    for record in store.list_records("tasks", all_users=True):
        if record["payload"].get("status") in TERMINAL:
            continue
        uid = record["user_id"]
        if not uid:
            logger.warning("task_without_owner_skipped", extra={"event": "recover_skip", "task": record["id"]})
            continue
        store.put("tasks", record["id"], {**record["payload"], "status": "interrupted",
                                          "stage": "服务曾中断，可从已完成章节继续"},
                  user_id=uid)


def active() -> bool:
    return any(record["payload"]["status"] not in TERMINAL for record in store.list_records("tasks", all_users=True))


@contextmanager
def maintenance_guard():
    with _lock:
        from app.services import research
        with research.maintenance_guard():
            if active():
                raise ValueError("请先等待或停止正在运行的写作任务，再恢复备份。")
            yield


def _run(task_id: str, flag: threading.Event) -> None:
    started = time.monotonic()
    try:
        # 后台线程显式建立任务归属用户的上下文：用量、纠错偏好、资料库
        # 检索等全部按该用户隔离，与请求线程中的行为一致。
        record = store.get("tasks", task_id, all_users=True)
        request_context.set_user_id(record["user_id"])
        payload = _update(task_id, status="running", stage="准备材料与写作要求")
        req = payload["payload"]
        if not req.get("category_id"):
            from app.services.kb_expression import KBGapError
            raise KBGapError("历史任务可以读取，新执行或继续写作必须选择细分类并核对知识库。")
        if flag.is_set():
            raise Cancelled()
        if payload["kind"] == "single":
            args = {key: req[key] for key in ("topic", "section", "domain", "facts", "negative_constraints", "document_type", "structure")}
            args.update(category_id=req.get("category_id", ""), extra_library_ids=req.get("extra_library_ids", []))
            if req.get('writing_skill'):
                args['writing_skill'] = req['writing_skill']
            result = None
            for event, data in pipeline.stream_section_chain(**args):
                if flag.is_set():
                    raise Cancelled()
                _publish(task_id, event, data, stage="检查、修订与事实核对" if event == "plan" else "组织成稿")
                if event == "final":
                    result = data
        else:
            pack = genre_pack.load_pack(req["document_type"])
            pack = digital_governance.apply(pack, req.get('writing_skill'), req['topic'], enforce=True)
            ordered = [name for name in genre_pack.structure(pack) if name in req["sections"]]
            skipped = [{"section": name, "reason": "unknown_section", "message": f"跳过结构外章节 {name}"}
                       for name in req["sections"] if name not in ordered]
            written = payload.get("completed", {})
            for item in skipped:
                _publish(task_id, "chapter_skipped", item)
            for index, name in enumerate(ordered, 1):
                if flag.is_set():
                    raise Cancelled()
                label = pack["sections"][name].get("label", name)
                other_section_facts = tuple(req["sections"][other] for other in ordered if other != name)
                if name in written:
                    from app.services import source_validation, composition
                    checked = source_validation.check_text(record["user_id"], req["category_id"],
                        written[name]["final_text"], req["sections"][name],
                        composition.kb_section_kind(name, req["document_type"]), req.get("extra_library_ids", []),
                        other_section_facts)
                    if checked["complete"] and not written[name].get("kb_gaps"):
                        written[name].update(source_mapping=checked["source_mapping"], kb_complete=True, kb_gaps=[])
                        _publish(task_id, "chapter_final", {"section": name, "result": written[name]})
                        continue
                _publish(task_id, "chapter_start", {"section": name, "label": label, "index": index, "total": len(ordered)},
                         stage=f"第 {index}/{len(ordered)} 章 · {label}")
                result = pipeline.run_section_chain(req["topic"], name, req["domain"], req["sections"][name],
                                                    req["negative_constraints"], req["document_type"], pack=pack,
                                                    category_id=req.get("category_id", ""),
                                                    extra_library_ids=req.get("extra_library_ids", []),
                                                    other_section_facts=other_section_facts)
                if flag.is_set():
                    raise Cancelled()
                written[name] = result
                _publish(task_id, "chapter_final", {"section": name, "result": result}, completed=written)
            ast, problems = document_ast.build_ast(req["document_type"], {name: written[name]["final_text"] for name in ordered},
                                                    req.get("citations"), req.get("artifacts"))
            result = {"document_type": req["document_type"], "topic": req["topic"], "written": written,
                      "skipped_sections": skipped, "ast": ast, "problems": problems}
            if req.get('writing_skill'):
                ast['writing_skill'] = req['writing_skill']
                ast['title'] = req['topic']
            _publish(task_id, "final", result)
        if flag.is_set():
            raise Cancelled()
        if req.get('writing_skill'):
            from app.services import docx_export
            if payload['kind'] == 'single':
                ast, _ = document_ast.build_ast(req['document_type'], {req['section']: result['final_text']})
                ast.update(writing_skill=req['writing_skill'], title=req['topic'])
            else:
                ast = result['ast']
            exported = docx_export.export_docx(ast)
            store.put('task_exports', task_id, exported)
            _update(task_id, word_export_ready=True)
        if flag.is_set():
            raise Cancelled()
        _update(task_id, status="completed", stage="已完成", result=result, elapsed_seconds=round(time.monotonic() - started, 1))
    except Cancelled:
        _update(task_id, status="cancelled", stage="已停止，完成的章节已保留", elapsed_seconds=round(time.monotonic() - started, 1))
    except Exception as exc:
        logger.error("task_failed", extra={"event": "task_failed", "kind": type(exc).__name__})
        _update(task_id, status="failed", stage="生成失败，可重试或继续", error="任务执行失败，请检查模型配置或诊断信息后继续。",
                elapsed_seconds=round(time.monotonic() - started, 1))
    finally:
        with _lock:
            _controls.pop(task_id, None)
