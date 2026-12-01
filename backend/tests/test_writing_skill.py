"""The user's writing rules must affect generation and preserve evidence limits."""

import base64
import hashlib
import io
import time
import zipfile
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import workspace_repository as store
from app.services import digital_governance as dg
from app.services import docx_export, document_ast, genre_pack, llm_writer, reviser, tasks

client = TestClient(app)
TOPIC = '数字政府转型研究'


def context(**changes):
    return {'id': 'digital_governance', 'topic_scope': TOPIC, 'reference_ids': ['dg-008', 'dg-009', 'dg-010'],
            'evidence_design': 'case', **changes}


def test_snapshot_is_complete_and_files_match_manifest():
    data = dg.catalog()
    assert len(data['references']) == 51 and len(data['glossary']) == 33
    assert {'references/01-论文库地图.md', 'references/06-核心概念界定词典.md',
            'references/10-议题文献库.md'} <= {item['path'] for item in data['files']}
    for item in data['files']:
        assert hashlib.sha256((dg.ROOT / 'source' / item['path']).read_bytes()).hexdigest() == item['sha256']
    assert client.get('/api/v1/writing-skills/digital-governance').status_code == 200
    assert client.get('/api/v1/writing-skills/digital-governance/sources/999').status_code == 404


def test_insufficient_or_duplicate_references_cannot_start_paid_task(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('model must not run before the bibliography gate')
    monkeypatch.setattr(llm_writer, 'get_client', forbidden)
    payload = {'topic': TOPIC, 'facts': '已有材料', 'writing_skill': context(reference_ids=['dg-008', 'dg-008'])}
    assert client.post('/api/v1/generate', json=payload).status_code == 422
    response = client.post('/api/v1/tasks', json={'kind': 'single', 'payload': payload})
    assert response.status_code == 400
    assert not store.list_records('tasks')


def test_internal_catalog_does_not_claim_a_search_or_full_text_reading():
    report = dg.prepare(TOPIC, context())
    assert report['ready'] and report['search_level'] == report['claim_level'] == 'L0'
    assert report['neighbors'] == []
    assert '不是已读取' in report['references'][0]['provenance']
    with pytest.raises(ValueError):
        dg.prepare(TOPIC, context(reference_ids=['invented']))
    assert not dg.prepare('完全不同的研究题目', context())['ready']


def test_evidence_level_requires_english_groups_and_actual_library_records():
    ctx = context(comparison_result='distinct')
    ctx['references'] = [{'id': 'user-abcd', 'title': 'Digital Government Study', 'authors': 'Example Author',
                          'year': 2025, 'publication': 'Synthetic test metadata', 'language': 'en', 'url': 'https://example.org/paper'}]
    ctx['reference_ids'].append('user-abcd')
    ctx['search_records'] = [{'language': 'zh' if group != 'english' else 'en', 'group': group,
                              'query': '真实检索记录的测试占位', 'url': 'https://example.org/search', 'searched_on': '2026-10-18'}
                             for group in ['same_topic', 'adjacent', 'theory', 'english']]
    assert dg.prepare(TOPIC, ctx)['search_level'] == 'L2'
    ctx['neighbors'] = [{'reference_id': key, 'library_id': 'missing-' + key, 'object': '对象信息',
                         'mechanism': '机制信息', 'contribution': '贡献说明', 'difference': '具体环节差异'}
                        for key in ctx['reference_ids'][:3]]
    assert dg.prepare(TOPIC, ctx)['claim_level'] == 'L2'
    for item in ctx['neighbors']:
        store.put('sources', item['library_id'], {'text': '测试原文，仅供故障注入测试使用。'})
    assert dg.prepare(TOPIC, ctx)['claim_level'] == 'L3'
    ctx['comparison_result'] = 'overlap'
    assert dg.prepare(TOPIC, ctx)['claim_level'] == 'L1'


def test_rule_checker_rejects_unsupported_gap_causality_and_citations():
    pack = dg.apply(genre_pack.load_pack('academic_paper'), context(), TOPIC)
    issues = dg.check('学界尚未研究此问题，本文首次提出框架。案例证明了因果效应，显著影响公众信任。张三（2026）认为这很重要。', pack)
    rules = {item['rule_id'].split(':')[-1] for item in issues}
    assert {'gap', 'causal', 'citation'} <= rules
    assert not any(item['rule_id'].endswith('causal') for item in dg.check('案例不能证明因果。', pack))
    assert not any(item['rule_id'].endswith('citation') for item in dg.check('黄璜（2020）讨论数字政府。', pack))


def test_prompts_include_selected_rules_without_transplanting_example_numbers():
    pack = dg.apply(genre_pack.load_pack('academic_paper'), context(concept_terms=['数字政府']), TOPIC)
    prompt = llm_writer.build_messages(TOPIC, 'method', '本研究访谈四位受访者。', [], [], [], pack=pack)
    system = prompt[0]['content']
    assert '断言上限 L0' in system and '案例只解释案例' in system
    assert '黄璜（2020）' in system and '值得注意的是可以使用' in system
    assert 'N=1047' not in system and '289城' not in system
    repair = llm_writer.build_repair_messages('有待修正', [], '事实', [], pack=pack)
    assert '断言上限 L0' in repair[0]['content']
    assert '_writing_skill' not in genre_pack.load_pack('academic_paper')
    from app.services.fact_checker import check
    masked = dg.fact_text('黄璜（2020）讨论数字政府。样本为2020人。', pack)
    problems = check(masked, '本研究没有提供样本数量。')
    assert len([item for item in problems if item['rule_id'] == 'fabrication:number:2020']) == 1
    assert masked.index('2020') == '黄璜（2020）讨论数字政府。样本为2020人。'.rindex('2020')
    assert '2020' not in dg.fact_text('北京大学课题组（黄璜执笔）（2020）讨论平台。', pack)
    assert not check('不能与已有研究结论作一致性判断。', '单案例材料。')


def test_review_and_rewrite_preserve_terms_titles_and_noncausal_boundaries():
    text = '值得注意的是，这并不意味着存在因果关系。黄璜（2020）讨论数字政府。'
    payload = {'text': text, 'section': 'discussion', 'document_type': 'academic_paper', 'writing_skill': context()}
    review = client.post('/api/v1/review', json=payload)
    assert review.status_code == 200
    issues = [item for items in review.json()['categories'].values() for item in items]
    assert not any(item['rule_id'] == 'sentence:ai_cliche_noteworthy' for item in issues)
    assert client.post('/api/v1/rewrite', json=payload).status_code == 400
    from app.services import rewriter
    rewritten = rewriter.run_rewrite(text, 'discussion', 'public_management', [], pack=dg.apply(genre_pack.load_pack('academic_paper'), context(), TOPIC))['text_after']
    assert '值得注意的是' in rewritten and '并不意味着存在因果关系' in rewritten
    title = dg.catalog()['references'][8]['title']
    pack = dg.apply(genre_pack.load_pack('academic_paper'), context(), TOPIC)
    revised = reviser.revise('文献《' + title + '》。\n\n第二段讨论证据边界。', 'discussion', ['赋能'], pack['language'])
    assert title in revised and '\n\n' in revised


def test_word_uses_skill_typography_and_current_text():
    ast, _ = document_ast.build_ast('academic_paper', {'method': '1.1 数据来源\n当前编辑的正文，不是原稿。'})
    ast.update(writing_skill=context(format='thesis'), title=TOPIC)
    exported = docx_export.export_docx(ast)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(exported['docx']))) as archive:
        xml = archive.read('word/document.xml').decode()
    ET.fromstring(xml)
    assert '宋体' in xml and '仿宋' in xml and '黑体' in xml and 'Times New Roman' in xml
    assert 'w:firstLineChars="200"' in xml and 'w:line="440"' in xml
    assert '当前编辑的正文' in xml
    assert not exported['compliance']['is_compliant_final']


def test_profile_task_survives_request_storage_and_prepares_word(controlled_kb):
    task_id = tasks.create('single', {'category_id':'public_management', 'topic': TOPIC, 'facts': '办事指南完成统一。', 'writing_skill': context()})['id']
    deadline = time.monotonic() + 10
    while task_id in tasks._controls and time.monotonic() < deadline:
        time.sleep(.02)
    state = tasks.view(task_id)
    assert state['status'] == 'completed'
    assert state['payload']['writing_skill']['reference_ids'] == context()['reference_ids']
    assert state['result']['writing_skill']['claim_level'] == 'L0'
    assert state['word_export_ready']
    assert client.get('/api/v1/tasks/' + task_id + '/exports').json()['docx']


def test_sync_and_stream_use_same_profile_for_multi_section(controlled_kb):
    payload = {'category_id':'public_management', 'topic': TOPIC, 'sections': {'method': '统一材料清单。'}, 'writing_skill': context()}
    response = client.post('/api/v1/write', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['written']['method']['writing_skill']['search_level'] == 'L0'
    stream = client.post('/api/v1/generate/stream', json={"category_id":"public_management", 'topic': TOPIC, 'facts': '已知材料', 'writing_skill': context()})
    assert stream.status_code == 200 and 'claim_level' in stream.text
