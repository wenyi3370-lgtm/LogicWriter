"""Import the user's writing skill as a portable, versioned local snapshot.

No source file is modified and no referenced external PDF/path is followed.
Only Markdown and the two named conversion scripts are copied, never executed.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / 'data/writing_skills/digital_governance'


def sync(source: Path):
    if not (source / 'SKILL.md').is_file():
        raise ValueError('The selected folder does not contain SKILL.md')
    manifest = []
    for file in sorted(source.rglob('*')):
        relative = file.relative_to(source)
        if not file.is_file() or '__pycache__' in relative.parts:
            continue
        if file.suffix != '.md' and str(relative).replace('\\', '/') not in {'scripts/md_to_docx.py', 'scripts/pdf_to_txt.py'}:
            continue
        content = file.read_bytes()
        destination = TARGET / 'source' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        manifest.append({'path': relative.as_posix(), 'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content)})
    references = []
    topic = ''
    text = (source / 'references/01-论文库地图.md').read_text(encoding='utf-8')
    cards = text.split('## 分域论文卡片', 1)[1].split('## 引用池', 1)[0]
    for line in cards.splitlines():
        if line.startswith('### '):
            topic = line[4:]
        match = re.match(r'(\d+)\. (.+?)｜(.+?)｜(.+?)｜(.+?)｜(.+)', line)
        if not match:
            continue
        number, title, authors, publication, method, _ = match.groups()
        year = re.search(r'\b(?:19|20)\d{2}', publication)
        references.append({'id': f'dg-{int(number):03d}', 'title': title, 'authors': authors,
                           'publication': publication, 'year': year.group() if year else '', 'theme': topic,
                           'method': method, 'status': 'needs_check' if '⚠' in line else 'skill_catalog',
                           'source': 'references/01-论文库地图.md', 'source_line': line,
                           'provenance': '用户 skill 的题录记录，未在本次整合中联网复核；不是已读取的论文全文'})
    glossary = []
    text = (source / 'references/06-核心概念界定词典.md').read_text(encoding='utf-8')
    for match in re.finditer(r'^\*\*(.+?)\*\*([^\n]*)\n(.*?)(?=^\*\*|^## |\Z)', text, re.M | re.S):
        term, kind, body = match.groups()
        glossary.append({'term': term, 'kind': kind.strip(), 'notes': body.strip(),
                         'source': 'references/06-核心概念界定词典.md'})
    text = (source / 'references/10-议题文献库.md').read_text(encoding='utf-8')
    topics = [{'title': match.group(1).strip(), 'notes': match.group(2).strip(),
               'source': 'references/10-议题文献库.md'}
              for match in re.finditer(r'^## 议题：([^\n]+)\n(.*?)(?=^## |\Z)', text, re.M | re.S)]
    data = {'id': 'digital_governance', 'name': '数字治理学术写作', 'upstream': 'digital-governance-writing',
            'files': manifest, 'references': references, 'glossary': glossary, 'topics': topics,
            'snapshot_sha256': hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()}
    (TARGET / 'catalog.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'files': len(manifest), 'references': len(references), 'concepts': len(glossary),
                      'topics': len(topics), 'snapshot': data['snapshot_sha256']}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    sync(parser.parse_args().source)
