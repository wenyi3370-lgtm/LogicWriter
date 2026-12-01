"""Behavioral acceptance for durable manuscripts, privacy and resumable jobs."""

import json
import threading
import time
from contextlib import closing
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import backup_repository, db
from app.repositories import workspace_repository as store
from app.services import document_ast, library, preference_settings, privacy, tasks, workspace, writer_profile
from app.services.llm_client import DailyTokenCounter, HttpxLLMClient

client = TestClient(app)


def save(record_id="paper", title="第一版", revision=0):
    return client.put('/api/v1/manuscripts/' + record_id,
                      json={"payload": {"kind": "single", "title": title, "data": {"final_text": title}},
                            "expected_revision": revision})


def test_manuscripts_never_evict_after_twelve_and_survive_new_connection():
    for i in range(18):
        assert save(str(i)).status_code == 200
    assert len(client.get('/api/v1/manuscripts').json()['items']) == 18
    db.init_db()
    assert len(workspace.list_manuscripts()) == 18


def test_stale_revision_cannot_overwrite_and_restore_is_a_new_version():
    first = save().json()
    second = save(title="第二版", revision=first['revision']).json()
    assert client.get('/api/v1/manuscripts/paper/versions/1').json()['title'] == '第一版'
    assert save(title="旧标签页", revision=first['revision']).status_code == 409
    assert client.get('/api/v1/manuscripts/paper').json()['title'] == "第二版"
    restored = client.post('/api/v1/manuscripts/paper/versions/restore',
                           json={"revision": first['revision'], "expected_revision": second['revision']}).json()
    assert restored['revision'] == 3 and restored['title'] == "第一版"
    assert len(client.get('/api/v1/manuscripts/paper/versions').json()['items']) == 3


def test_soft_delete_stops_autosave_and_can_restore():
    first = save().json()
    assert client.delete('/api/v1/manuscripts/paper').status_code == 200
    assert client.get('/api/v1/manuscripts/paper').status_code == 404
    assert save(revision=first['revision']).status_code == 409
    assert client.get('/api/v1/manuscripts?deleted=true').json()['items'][0]['id'] == 'paper'
    assert client.post('/api/v1/manuscripts/paper/restore').status_code == 200
    assert client.get('/api/v1/manuscripts/paper').status_code == 200


def test_backup_roundtrip_invalid_backup_never_changes_data():
    save()
    content = client.get('/api/v1/system/backup').content
    save(title='备份之后', revision=1)
    invalid = client.post('/api/v1/system/restore', files={"file": ('bad.db', b'invalid')})
    assert invalid.status_code == 400
    assert workspace.list_manuscripts()[0]['title'] == '备份之后'
    restored = client.post('/api/v1/system/restore', files={"file": ('backup.sqlite3', content)})
    assert restored.status_code == 200, restored.text
    assert workspace.list_manuscripts()[0]['title'] == '第一版'
    rollback = db.DB_FILE.parent / 'backups' / restored.json()['rollback_file']
    assert rollback.is_file()
    with closing(sqlite3.connect(rollback)) as conn:
        assert '备份之后' in conn.execute("SELECT payload FROM workspace_records WHERE id='paper'").fetchone()[0]


def test_backup_with_wrong_columns_is_rejected_before_restore(tmp_path):
    save()
    content = backup_repository.backup_bytes()
    bad = tmp_path / 'bad.sqlite3'
    bad.write_bytes(content)
    with closing(sqlite3.connect(bad)) as conn:
        conn.execute('DROP TABLE llm_usage')
        conn.execute('CREATE TABLE llm_usage(x TEXT)')
        conn.commit()
    with pytest.raises(ValueError, match='结构不完整'):
        backup_repository.restore_bytes(bad.read_bytes())
    assert workspace.list_manuscripts()[0]['title'] == '第一版'


def test_restore_backup_before_workspace_upgrade(tmp_path):
    path = tmp_path / 'before-upgrade.sqlite3'
    path.write_bytes(backup_repository.backup_bytes())
    with closing(sqlite3.connect(path)) as conn:
        for table in ['workspace_versions', 'workspace_records', 'llm_usage']:
            conn.execute('DROP TABLE ' + table)
        conn.commit()
    backup_repository.restore_bytes(path.read_bytes())
    assert workspace.list_manuscripts() == []
    assert save().status_code == 200


def test_current_edited_text_and_order_feed_markdown_and_docx():
    ast, _ = document_ast.build_ast('academic_paper', {'method': '旧方法', 'results': '旧结果'})
    composed = workspace.compose('academic_paper', [{'id': 'results', 'text': '新结果为0.872。'}, {'id': 'method', 'text': '新的研究方法。'}], ast)
    assert [section['section'] for section in composed['ast']['sections']] == ['results', 'method']
    text = client.post('/api/v1/export/markdown', json={'ast': composed['ast']}).json()['markdown']
    assert '旧结果' not in text and text.index('新结果') < text.index('新的研究方法')
    response = client.post('/api/v1/export/docx', json={'ast': composed['ast']})
    import base64
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(response.json()['docx']))) as archive:
        xml = archive.read('word/document.xml').decode()
    assert '新结果为0.872' in xml and '旧结果' not in xml


def test_compose_preserves_artifact_and_citations():
    ast, _ = document_ast.build_ast('academic_paper', {'results': '见表1与研究[1]。'}, [{'id': 1, 'title': '研究'}],
                                     [{'kind': 'table', 'label': '表1', 'section': 'results', 'artifact': {'headers': ['A'], 'rows': [['1']]}}])
    edited = workspace.compose('academic_paper', [{'id': 'results', 'text': '编辑稿保留表1与引用[1]。'}], ast)['ast']
    assert edited['citations'] == ast['citations']
    assert any(node['type'] == 'table' for node in edited['sections'][0]['nodes'])


def test_compose_preserves_titles_and_only_unchanged_evidence():
    previous = {'document_type': 'media_article', 'sections': [{'section': 'body', 'title': '来源标题',
        'nodes': [{'type': 'paragraph', 'text': '原话[1]。', 'citation_evidence': [{'citation_id': 1}],
                   'formula_definitions': [{'symbol': 'x', 'meaning': '原始定义'}]}]}], 'citations': [{'id': 1}]}
    same = workspace.compose('media_article', [{'id': 'body', 'text': '原话[1]。'}], previous)['ast']['sections'][0]
    assert same['title'] == '来源标题' and same['nodes'][0]['citation_evidence']
    changed = workspace.compose('media_article', [{'id': 'body', 'title': '新标题', 'text': '另一论断[1]。'}], previous)['ast']
    assert changed['sections'][0]['title'] == '新标题'
    assert 'citation_evidence' not in changed['sections'][0]['nodes'][0]
    assert 'formula_definitions' not in changed['sections'][0]['nodes'][0]


def test_library_optional_original_page_and_exact_evidence():
    response = client.post('/api/v1/documents/parse', data={'save_to_library': 'true', 'keep_original': 'true'},
                           files={'file': ('研究.md', '# 研究\n\n样本来自已经确认的3264条办件记录。'.encode())})
    assert response.status_code == 200, response.text
    source_id = response.json()['source_id']
    assert source_id
    assert client.get('/api/v1/library/' + source_id + '/original').content.startswith(b'#')
    assert client.post('/api/v1/library/' + source_id + '/reparse').status_code == 200
    hit = library.evidence('样本来自已经确认的3264条办件记录。', [source_id])
    assert hit['items'][0]['paragraph'] >= 1
    assert library.evidence('样本是办件数据。', [source_id])['items'] == []
    assert client.get('/api/v1/library').json()['items'][0]['has_original']
    client.delete('/api/v1/library/' + source_id)
    assert source_id in library.evidence('原文', [source_id])['missing_sources']


def test_privacy_redaction_is_optional_and_applied_at_model_boundary():
    text = '邮箱 a@example.com 手机13812345678'
    found = privacy.inspect(text)
    assert len(found['items']) == 2 and '13812345678' not in found['redacted']
    captured = []
    def handler(request):
        captured.append(json.loads(request.content)['messages'][0]['content'])
        return httpx.Response(200, json={'choices': [{'message': {'content': '正文'}}], 'usage': {'total_tokens': 3}})
    model = HttpxLLMClient(base_url='https://example.test', model='fake', transport=httpx.MockTransport(handler))
    model.complete([{'role': 'user', 'content': text}])
    assert captured[-1] == text
    from app.core import request_context
    store.put('settings', f"{request_context.current_user_id()}:privacy", {'redact_pii': True})
    model.complete([{'role': 'user', 'content': text}])
    assert '13812345678' not in captured[-1] and 'a@example.com' not in captured[-1]


def test_usage_survives_new_counter_and_diagnostics_never_disclose_key():
    counter = DailyTokenCounter()
    counter.add(42, 'test')
    assert DailyTokenCounter().used_today() == 42
    data = client.get('/api/v1/system/diagnostics').json()
    assert data['database_integrity'] == 'ok' and 'api_key' not in json.dumps(data).lower()


def test_preference_disabled_and_genre_scope_and_reversible_correction():
    learned = client.post('/api/v1/corrections', json={'original': '技术赋能形成闭环。', 'edited': '技术帮助改进服务。'}).json()
    assert '赋能' in [item['pattern'] for item in writer_profile.disliked_patterns()]
    client.put(f"/api/v1/corrections/{learned['id']}/settings", json={'excluded': True})
    assert '赋能' not in [item['pattern'] for item in writer_profile.disliked_patterns()]
    client.put(f"/api/v1/corrections/{learned['id']}/settings", json={'excluded': False, 'genre': 'academic_paper'})
    assert '赋能' in [item['pattern'] for item in writer_profile.disliked_patterns('academic_paper')]
    assert '赋能' not in [item['pattern'] for item in writer_profile.disliked_patterns('policy_report')]
    preference = client.post('/api/v1/preferences', json={'genre': 'policy_report', 'value': '短段落', 'kind': 'guidance'}).json()
    assert '短段落' not in writer_profile.prompt_guidance('academic_paper')
    assert '短段落' in writer_profile.prompt_guidance('policy_report')
    client.put('/api/v1/preferences/' + preference['id'], json={**preference, 'enabled': False})
    assert '短段落' not in writer_profile.prompt_guidance('policy_report')
    assert preference_settings.custom('policy_report')[0]['enabled'] is False


def wait_task(task_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = tasks.view(task_id)
        if result['status'] in tasks.TERMINAL:
            # Wait until finally removes worker before fixture changes the DB.
            while task_id in tasks._controls and time.monotonic() < deadline:
                time.sleep(.01)
            return result
        time.sleep(.01)
    pytest.fail('job did not finish')


def test_failed_multi_job_resumes_without_repeating_completed_sections(monkeypatch, controlled_kb):
    calls = []
    def write(topic, section, *args, **kwargs):
        calls.append(section)
        if section == 'results' and calls.count('results') == 1:
            raise RuntimeError('simulated interruption')
        return {'final_text': '材料记载' + args[1] + '。'}
    monkeypatch.setattr(tasks.pipeline, 'run_section_chain', write)
    task_id = tasks.create('multi', {'category_id':'public_management', 'topic': '测试主题', 'sections': {'method': '方法', 'results': '结果'}})['id']
    assert wait_task(task_id)['status'] == 'failed'
    tasks.resume(task_id)
    finished = wait_task(task_id)
    assert finished['status'] == 'completed' and calls.count('method') == 1
    assert set(finished['result']['written']) == {'method', 'results'}
    cursor = finished['events'][-1]['sequence']
    assert tasks.view(task_id, cursor)['events'] == []


def test_job_cancellation_and_restart_recovery(monkeypatch, confirmed_kb):
    entered = threading.Event()
    release = threading.Event()
    def write(*args, **kwargs):
        entered.set()
        release.wait(5)
        return {'final_text': '不应发布的正文'}
    monkeypatch.setattr(tasks.pipeline, 'run_section_chain', write)
    task_id = tasks.create('multi', {'category_id':'public_management', 'topic': '测试主题', 'sections': {'method': '材料'}})['id']
    assert entered.wait(5)
    try:
        assert tasks.cancel(task_id)['status'] == 'cancel_requested'
        assert client.post('/api/v1/system/restore', files={'file': ('x', b'x')}).status_code == 400
    finally:
        release.set()
    state = wait_task(task_id)
    assert state['status'] == 'cancelled' and 'result' not in state
    store.put('tasks', 'interrupted', {'status': 'running', 'events': [], 'kind': 'multi', 'completed': {'method': {'final_text': '保留'}}})
    tasks.recover_interruptions()
    assert tasks.view('interrupted')['status'] == 'interrupted'
    assert 'method' in tasks.view('interrupted')['completed']


@pytest.mark.parametrize('status', ['completed', 'failed', 'cancelled', 'interrupted'])
def test_startup_keeps_existing_terminal_task_status(status):
    store.put('tasks', 'terminal-task', {'status': status, 'result': {'final_text': '保留的历史正文'}})
    tasks.recover_interruptions()
    assert tasks.view('terminal-task')['status'] == status
    assert tasks.view('terminal-task')['result']['final_text'] == '保留的历史正文'


@pytest.mark.parametrize('text,facts,rule', [
    ('样本为3264条。', '样本为3,264条。', None),
    ('费用为10000元。', '费用为1万元。', None),
    ('提高4.6%。', '提高4.6个百分点。', 'fabrication:unit'),
    ('下降4.6个百分点。', '提高4.6个百分点。', 'fabrication:direction'),
    ('数值为0.87。', '数值为0.872。', 'fabrication:number:0.87'),
])
def test_numeric_format_units_and_direction(text, facts, rule):
    from app.services.fact_checker import check
    issues = check(text, facts)
    if rule:
        assert any(item['rule_id'] == rule for item in issues)
    else:
        assert not issues


def test_unsourced_policy_and_literature_claims_are_review_warnings():
    from app.services.fact_checker import check
    issues = check('现有研究集中于供给端。上级部门要求统一部署。', '研究关注服务体验。')
    assert {item['rule_id'] for item in issues} == {'fabrication:context:literature', 'fabrication:context:policy'}
    assert all(item['level'] == 'warning' for item in issues)
