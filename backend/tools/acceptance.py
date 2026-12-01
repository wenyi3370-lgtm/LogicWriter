"""Explicit opt-in real provider acceptance. Never prints credentials or prompts."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import request_context
from app.repositories.db import init_db
from app.services import llm_writer, pipeline
from app.services.llm_client import LLMError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", help="Authorize real, metered provider requests")
    parser.add_argument("--output", default="../docs/acceptance")
    parser.add_argument("--append", action="store_true", help="Keep already reviewed inputs and run only added cases")
    args = parser.parse_args()
    if not args.run:
        parser.error("Real requests require --run")
    init_db()
    # 验收运行在独立工具身份下：用量账目按该身份落库，不混入真实用户。
    request_context.set_user_id("acceptance")
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    report = {"date": datetime.now().isoformat(), "smoke": {}, "cases": []}
    previous = folder / 'real-model.json'
    if args.append and previous.exists():
        report['cases'] = json.loads(previous.read_text(encoding='utf-8'))['cases']
    try:
        result = llm_writer.get_client().complete([{"role": "user", "content": "仅回复测试成功"}], max_tokens=16, temperature=0)
        report["smoke"] = {"ok": True, "model": result.model, "usage": result.usage, "latency_ms": result.latency_ms}
    except LLMError as exc:
        report["smoke"] = {"ok": False, "code": exc.code, "message": str(exc)}
    if report["smoke"].get("ok"):
        samples = [
            ("academic_paper", "results", "模型A的F1值为0.872，比基线提高4.6个百分点。"),
            ("academic_paper", "results", "共收集3,264份问卷，有效问卷为3,100份。"),
            ("academic_paper", "method", "采用半结构访谈与主题编码分析。受访者均已签署知情同意书。"),
            ("academic_paper", "limitations", "样本仅来自一个地区，访谈时段集中在夏季。"),
            ("academic_paper", "discussion", "技术体验与持续参与意愿呈正相关。本研究没有识别因果关系。"),
            ("academic_paper", "research_question", "研究关注数字服务使用体验。"),
            ("policy_report", "background", "材料清单不统一，群众需要重复提交证明。"),
            ("policy_report", "implementation", "已上线办理进度查询，计划统一办事指南。"),
            ("academic_paper", "literature_review", "材料甲讨论数字服务可用性，材料乙讨论用户信任。两份材料均未检验二者的关系。此处甲乙为验收材料占位名，不是正式文献。"),
            ("policy_report", "measures", "计划由政务服务中心统一材料清单，各窗口按统一清单受理，不重复收取已提交证明。"),
            ("policy_report", "evaluation", "上线查询后，平均咨询次数从3次降为2次。没有对照组，不能确认变化由系统上线导致。"),
            ("policy_report", "recommendations", "现有问题是办事指南不统一。建议由政务服务中心核对并公开统一指南，实施前征求窗口人员意见。"),
            ("academic_paper", "results", ""),
        ]
        from app.services.genre_pack import load_pack
        for genre, section, facts in samples:
            if any(item['genre'] == genre and item['section'] == section and item['facts'] == facts for item in report['cases']):
                continue
            if section not in load_pack(genre)["structure"]:
                section = load_pack(genre)["structure"][0]
            data = pipeline.run_section_chain("数字公共服务改进", section, "public_management", facts,
                                              ["赋能", "闭环"], genre)
            from app.services.fact_checker import check
            report["cases"].append({"genre": genre, "section": section, "facts": facts, "result": data,
                                    "final_fact_issues": check(data['final_text'], facts, '数字公共服务改进'),
                                    "human_review": "pending"})
    (folder / "real-model.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 真实模型验收", "", f"执行时间 {report['date']}", "", f"连接检查 {json.dumps(report['smoke'], ensure_ascii=False)}", "",
             "以下材料为合成验收样本，不冒充真实调研数据。",
             "评审每项按 1 至 5 分记录事实忠实、章节适配、表达清晰、可追溯和修改成本。数值编造或因果夸大为否决项。", ""]
    sources = [item['result'].get('draft_source') for item in report['cases']]
    lines.extend([f"模型成稿 {sources.count('llm')} / {len(sources)} 组。模板回退 {sources.count('template')} 组。", ""])
    for i, item in enumerate(report["cases"], 1):
        lines.extend([f"## 样本 {i} {item['genre']} {item['section']}", "", "材料", item["facts"], "", "成稿", item["result"]["final_text"], "",
                      "自动事实提示 " + str(len(item.get('final_fact_issues', []))) + " 项。规则未发现问题不代表语义已完全核实。", "",
                      "人工评分待填写　事实 __ / 章节 __ / 表达 __ / 来源 __ / 修改成本 __", ""])
    # 评审记录不被重跑覆盖：已有完成的评审文件时，本次样本清单另存带日期副本
    review_file = folder / "REAL_MODEL_REVIEW.md"
    if review_file.exists() and "评审完成" in review_file.read_text(encoding="utf-8"):
        target = folder / f"REAL_MODEL_REVIEW-{datetime.now().strftime('%Y%m%d-%H%M')}.md"
    else:
        target = review_file
    target.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"smoke": report["smoke"], "cases": len(report["cases"]), "output": str(folder)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
