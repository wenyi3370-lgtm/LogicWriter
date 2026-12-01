"""Adapt the user's skill to existing genres without treating examples as facts.

The snapshot is a source of writing guidance and bibliographic candidates, not
proof that a search/full-text review was completed for a new topic.
"""

import copy
import json
import re
from functools import lru_cache

from app.core.config import DATA_DIR
from app.repositories import workspace_repository as store
from app.schemas.writing_skill import DigitalGovernanceContext
from app.services.linter import build_issue

ROOT = DATA_DIR / 'writing_skills/digital_governance'


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads((ROOT / 'catalog.json').read_text(encoding='utf-8'))


def public_catalog() -> dict:
    data = catalog()
    return {**data, 'references': [{key: value for key, value in item.items() if key != 'source_line'} for item in data['references']],
            'topics': [{**item, 'notes': item['notes'][:500]} for item in data['topics']],
            'notice': '题录与概念来自你的 skill 快照，本次未重新联网核验。选入议题不等于已读全文。'}


def source_document(index: int) -> dict:
    files = catalog()['files']
    if not 0 <= index < len(files) or not files[index]['path'].endswith('.md'):
        raise KeyError(index)
    path = (ROOT / 'source' / files[index]['path']).resolve()
    if not path.is_relative_to((ROOT / 'source').resolve()):
        raise KeyError(index)
    return {'path': files[index]['path'], 'text': path.read_text(encoding='utf-8')}


def prepare(topic: str, context: dict) -> dict:
    context = DigitalGovernanceContext.model_validate(context).model_dump(mode='json')
    data = catalog()
    ids = list(dict.fromkeys(context['reference_ids']))
    by_id = {item['id']: item for item in data['references']}
    for item in context['references']:
        by_id[item['id']] = {**item, 'year': str(item['year']), 'status': 'user_metadata',
                            'provenance': '用户录入的题录和来源网址，系统未代为联网核验'}
    if any(key not in by_id for key in ids):
        raise ValueError('所选文献不在当前 skill 的引用池中，请重新选择。')
    selected = [by_id[key] for key in ids]
    usable = [item for item in selected if item['status'] != 'needs_check']
    warnings = []
    topic_changed = bool(topic and context['topic_scope'].strip() != topic.strip())
    if topic_changed:
        warnings.append('题目与文献记录的适用题目不同，请先确认文献用于本题。更换议题后检索与最近邻记录需要重新核对。')
    if len(usable) < 3:
        warnings.append('议题文献不足 3 篇。请先整理至少 3 篇与当前题目直接相关的文献，再使用此 skill 起草。')
    if len(usable) != len(selected):
        warnings.append('有文献在 skill 中标为待核，暂不进入模型引用范围。')
    languages = {item['language'] for item in context['search_records']}
    groups = {item['group'] for item in context['search_records']}
    level = 1 if 'zh' in languages else 0
    if len(usable) >= 3 and any(item.get('language') == 'en' for item in usable) and languages >= {'zh', 'en'} and groups >= {'same_topic', 'adjacent', 'theory', 'english'}:
        level = 2
    neighbors = []
    for item in context['neighbors']:
        if item['reference_id'] not in {reference['id'] for reference in usable}:
            continue
        source = store.get('sources', item['library_id'])
        if source and source['payload'].get('text', '').strip():
            neighbors.append(item)
    if level >= 2 and len({item['reference_id'] for item in neighbors}) >= 3:
        level = 3
    if context['comparison_result'] != 'distinct':
        claim_level = min(level, 1)
    else:
        claim_level = level
    if topic_changed:
        level = claim_level = 0
    if level == 0:
        warnings.append('尚无本题的检索记录，只允许切入点与研究定位表述，不写研究空白。')
    if context['comparison_result'] == 'overlap':
        warnings.append('最近邻存在重叠，贡献使用补充、在其基础上等表述。')
    if len(neighbors) != len(context['neighbors']):
        warnings.append('部分最近邻没有关联可读取的资料，未计入全文比较等级。')
    concepts = [item for item in data['glossary'] if item['term'] in context['concept_terms']]
    if len(concepts) != len(set(context['concept_terms'])):
        raise ValueError('所选概念不在当前词典中，请重新选择。')
    if not concepts:
        warnings.append('尚未选择核心概念，可先在概念词典中核对界定与相邻概念边界。')
    recommendations = sorted(data['references'], key=lambda item: -sum(
        term in item['title'] for term in re.findall(r'数字政府|数字治理|政务|数据|算法|人工智能|形式主义|负担|人机|协同', topic)))[:8]
    return {'id': 'digital_governance', 'name': data['name'], 'snapshot': data['snapshot_sha256'],
            'topic': topic, 'context': context, 'references': usable, 'concepts': concepts,
            'search_level': f'L{level}', 'claim_level': f'L{claim_level}', 'neighbors': neighbors,
            'ready': len(usable) >= 3 and not topic_changed, 'warnings': warnings, 'recommendations': recommendations,
            'evidence_notice': '等级按本稿录入的检索记录和关联资料推导，不表示系统已独立完成联网查新或阅读。',
            'allowed_claim': '仅写本文切入点，不写缺口与首次声明' if claim_level == 0 else
            ('可概述有题录支撑的中文研究，不写强缺口' if claim_level == 1 else
             ('可比较中英文研究路径，不写首次或全领域空白' if claim_level == 2 else '只对已比较的最近邻与明确环节作有限缺口判断'))}


def apply(pack: dict, context: dict | None, topic: str = '', enforce: bool = False) -> dict:
    if not context:
        return pack
    result = prepare(topic, context)
    if enforce and not result['ready']:
        raise ValueError(result['warnings'][0])
    effective = copy.deepcopy(pack)
    effective['_writing_skill'] = result
    effective['language'].update({'preserve_evidence_boundaries': True, 'preserve_paragraphs': True,
                                  'preserve_source_terms': True, 'protected_titles': [item['title'] for item in result['references']],
                                  'preserve_expressions': ['值得注意的是', '赋能'],
                                  'ignore_rule_ids': ['sentence:ai_cliche_noteworthy', 'sentence:ai_abstraction_empower',
                                                      'neologism:赋能', 'punctuation:quotation_marks']})
    # 第一部分改造：数字治理模式不再放行破折号与分号——pack 的 allow_* 不设置，
    # Linter/修订器按全局默认一律禁止，旧 skill 的自动放行不继承。
    for name, section in effective['sections'].items():
        # Old generic requirements must not force unsupported literature gaps.
        section['logic_tasks'] = [item for item in section.get('logic_tasks', []) if not re.search('研究不足|文献缺口', item)]
        if name in {'literature_review', 'research_question', 'discussion', 'recommendations'}:
            section['logic_tasks'].append(result['allowed_claim'])
    return effective


def reference_facts(pack: dict) -> str:
    report = pack.get('_writing_skill')
    if not report:
        return ''
    return '\n参考文献题录（仅允许作者、年份和题名，不作为本研究数据）：\n' + '\n'.join(
        f"{item['authors']}（{item['year']}）《{item['title']}》" for item in report['references'])


def fact_text(text: str, pack: dict) -> str:
    """Exempt exact bibliography spans, never whitelist their years as data."""
    report = pack.get('_writing_skill')
    if not report:
        return text
    masked = text
    for item in report['references']:
        title = '《' + item['title'] + '》'
        masked = masked.replace(title, ' ' * len(title))
        for left, right in [('（', '）'), ('(', ')')]:
            citation = item['authors'] + left + item['year'] + right
            masked = masked.replace(citation, ' ' * len(citation))
    pattern = re.compile(r'([\u4e00-\u9fff]{2,12}|[A-Z][A-Za-z-]{1,30}(?:\s+et\s+al\.?)?)\s*[（(]((?:19|20)\d{2})[）)]')
    for match in pattern.finditer(masked):
        author, year = match.groups()
        if any(item['year'] == year and (any(name and name in author for name in _author_names(item['authors'])) or
               any(name in author.lower() for name in re.findall(r'[a-z-]{2,}', item['authors'].lower())))
               for item in report['references']):
            masked = masked[:match.start()] + ' ' * len(match.group()) + masked[match.end():]
    return masked


def prompt(pack: dict) -> str:
    report = pack.get('_writing_skill')
    if not report:
        return ''
    context = report['context']
    approach = {'empirical': '实证论文按对象、数据、方法、发现和证据边界组织，不编造识别策略与统计量。',
                'theoretical': '理论论文按概念、维度、命题和解释框架推进，不套用实验或回归研究的步骤。',
                'review': '综述按主题分支、时间脉络、概念谱系或视角比较组织，不按国内外简单罗列。'}[context['approach']]
    lines = ['数字治理写作规则，来自用户 digital-governance-writing skill。',
             '写作方法与范例不等于研究事实。只有用户材料能支撑本研究数据，不移植范文的样本、政策或实验数值。',
             '每段先给论点再给证据。使用常用连接词，句段长短随论证变化，不追求规避检测工具或模仿某一作者。',
             '只引用下列用户已选择的题录，不编造作者、年份、期刊、页码。未读原文不引用原话，不声称已读全文。',
             '题录只证明文献存在。没有用户提供的原文或研究笔记时，不从题名推断研究发现，不把写作范本转写成领域结论。',
             reference_facts(pack), f"当前检索记录等级 {report['search_level']}，断言上限 {report['claim_level']}。{report['allowed_claim']}。",
             '无范围限定的学界空白、首次提出、填补空白等声明一律不用。局部文献样本不能推出全领域没有研究。',
             {'distinct': '只有差异和证据明确时才可用拓展、深化，并说明具体推进环节。',
              'overlap': '存在重叠时贡献只用补充、从另一侧面、在其基础上。',
              'unconfirmed': '差异无法确认时只用尝试、提供一个视角，不用拓展、深化或填补空白。'}[context['comparison_result']],
             '缺少证据时改写为本文从某问题切入，不把检索不足等免责声明写进正文。',
             '案例只解释案例中的过程，观察资料只作关联描述，实验也必须有用户给出的统计证据才可写显著影响。',
             '概念先界定再使用，与相邻概念划界，界定与操作化维度对应。词典是释义笔记，不冒充论文逐字引文。',
             '值得注意的是可以使用。避免值得玩味的是、心理阀门、沉默的超载、着墨甚少等无依据修辞。',
             '引号只用于专名、概念首次出现和真实引语。保留真实术语与书名。破折号与分号在所有文体一律不用，结构化列举改用编号句式。',
             '必须保留非因果、未检验、不能外推等必要边界，不为了简洁删除证据限制。', approach,
             f"证据设计为 {context['evidence_design']}；无法确认时使用谨慎表述，不提高断言强度。"]
    if report['concepts']:
        lines.append('已选概念笔记，先核对来源再释义：\n' + '\n'.join(item['term'] + '\n' + item['notes'] for item in report['concepts']))
    if report['neighbors']:
        lines.append('用户填写的最近邻比较，不得扩展范围：\n' + json.dumps(report['neighbors'], ensure_ascii=False))
    if context['format'] == 'thesis':
        lines.append('学位论文章节在必要处增加承接段，章末用本章小结，不把章级总结写成政策建议。材料较少时不硬凑过渡段字数。')
    return '\n'.join(lines)


def check(text: str, pack: dict, facts: str = '') -> list[dict]:
    report = pack.get('_writing_skill')
    if not report:
        return []
    issues = []
    def issue(rule, message, match, suggestion):
        issues.append(build_issue('logic', 'warning', message, 'skill:digital_governance:' + rule, match.span(), suggestion))
    gap = re.compile(r'(?:学界|国内外|所有|整个领域).{0,22}(?:尚未|没有|未有|空白)|首次(?:提出|揭示|发现|构建)|填补.{0,12}空白|(?:尚未有研究|缺乏系统考察|欠缺统一框架|尚少有研究|仍是空白)|(?:既有|已有|现有|相关)研究[^。！？]{0,28}(?:尚未|缺少|不足|欠缺)|(?:尚未|缺乏|缺少|欠缺)[^。！？]{0,10}(?:研究|考察|框架)')
    for match in gap.finditer(text):
        prefix = text[max(0, match.start()-10):match.start()]
        if re.search(r'不(?:能|得|应)|没有声称|不能声称', prefix):
            continue
        sentence = re.split('[。！？]', text[:match.end()])[-1]
        bounded = any(word in sentence for word in ['所比较', '所读', '所选', '这些文献', '上述文献'])
        if report['claim_level'] != 'L3' or not bounded or '首次' in match.group() or '空白' in match.group() or re.match('学界|国内外|所有|整个领域', match.group()):
            issue('gap', '缺口断言超出本稿证据范围。' + report['allowed_claim'], match, '改为有来源的有限比较或本文切入点，不把库内未见写成学界未有')
    if report['context']['evidence_design'] != 'experiment':
        for match in re.finditer(r'显著影响|证明.{0,10}因果|产生.{0,8}因果效应', text):
            if not re.search(r'不能|未能|无法|不代表|并非', text[max(0, match.start()-8):match.start()]):
                issue('causal', '当前材料未声明实验设计，不能把案例或观察关系写成已识别的因果影响。', match, '依证据改为呈现、关联或可能机制，并保留必要限制')
    for match in re.finditer(r'值得玩味的是|心理阀门|沉默的超载|着墨甚少|概念脱胎于|理论空隙', text):
        issue('style', '命中 skill 标注的无依据修辞，请使用有语料出处的常用表达。', match, '按写作风格规范第六节核对并改写')
    for match in re.finditer(r'本文不据题录|受检索.{0,6}限制|由于检索.{0,6}不足|本次检索.{0,6}未能|本章回到研究的核心发现|以下解释均围绕', text):
        issue('process_note', '检索过程免责声明或机械导航句不应进入论文正文。', match, '删除过程解释，直接写论点与证据；保留非因果等实质性研究边界')
    for match in re.finditer(r'([\u4e00-\u9fff]{2,12}(?:等)?)[（(]((?:19|20)\d{2})[）)]', text):
        author, year = match.groups()
        if not any(item['year'] == year and any(name and name in author for name in _author_names(item['authors'])) for item in report['references']):
            issue('citation', '作者与年份不在本稿选定的引用池中，请核对题录。', match, '仅保留已选择且可核对的作者年份，不补写文献')
    for match in re.finditer(r'([A-Z][A-Za-z-]{1,30})(?:\s+et\s+al\.?)?\s*[（(]((?:19|20)\d{2})[）)]', text):
        author, year = match.groups()
        if not any(item['year'] == year and author.lower() in re.findall(r'[A-Za-z-]+', item['authors'].lower()) for item in report['references']):
            issue('citation', '英文作者与年份不在本稿选定的引用池中，请核对题录。', match, '核对英文文献作者和年份，不能补写来源')
    if '；' in text or '——' in text:
        match = re.search('；|——', text)
        issue('semicolon', '数字治理模式不再放行破折号与分号，与所有文体一致。', match, '改为句号或逗号；结构化列举用「一是/二是」编号句式表达')
    return issues


def _author_names(authors: str) -> list[str]:
    return [re.sub('等$|执笔$', '', name).strip() for name in re.split('[、，,和（）()]', authors)]
