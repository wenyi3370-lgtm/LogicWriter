"""Heading numbering and source-backed transitions under the agreed v0.4 rules."""
import re


def heading(text):
    line = text.strip()
    if re.match(r"^\d+(?:\.\d+){3,}(?:\s|$)", line):
        raise ValueError("四级须采用（1）（2）（3），不能使用 1.1.1.1")
    patterns = ((3, r"^(\d+\.\d+\.\d+)\s+(.+)$"), (2, r"^(\d+\.\d+)\s+(.+)$"),
                (4, r"^[（(](\d+)[）)]\s*(.+)$"))
    for level, pattern in patterns:
        match = re.match(pattern, line)
        if match and len(line) <= 60:
            return level, match[1], match[2]
    if re.match(r"^#{1,6}\s", line):
        raise ValueError("请采用章标题及 1.1、1.1.1、（1）层级编号")
    return None


def inspect_section(section, chapter, academic, add):
    gaps, transitions, lines = [], [], []
    for index, node in enumerate(section["nodes"], 1):
        if node.get("type") != "paragraph":
            continue
        for line_index, text in enumerate(node.get("text", "").splitlines(), 1):
            if not text.strip():
                continue
            location = f"{section['section']}/节点{index}/行{line_index}"
            try:
                parsed = heading(text)
            except ValueError as exc:
                gaps.append(f"{location}：{exc}")
                parsed = None
            lines.append((text.strip(), parsed, location))
    previous, numbers, seen_h2 = 1, {}, False
    for i, (text, parsed, location) in enumerate(lines):
        if not parsed:
            continue
        level, number, title = parsed
        add(title, "title" if academic else None, location + "/标题")
        if level > previous + 1:
            gaps.append(f"{location}标题层级跳跃")
        if level == 4:
            key, ordinal = "fourth", int(number)
            if previous < 3:
                gaps.append(f"{location}四级标题缺少所属三级节")
            if ordinal != numbers.get(key, 0) + 1:
                gaps.append(f"{location}四级标题须在所属三级节内从（1）顺序编号")
            numbers[key] = ordinal
        else:
            parts = tuple(map(int, number.split(".")))
            parent, ordinal = parts[:-1], parts[-1]
            if parts[0] != chapter or ordinal != numbers.get(parent, 0) + 1:
                gaps.append(f"{location}章节编号不连续或不属于当前章")
            if level == 3 and parent[-1] != numbers.get((chapter,), 0):
                gaps.append(f"{location}三级标题不属于当前二级节")
            numbers[parent] = ordinal
            numbers["fourth"] = 0
        if academic and (level == 2 and not seen_h2 or level == 3 and previous == 2):
            start = next((j + 1 for j in range(i - 1, -1, -1) if lines[j][1]), 0)
            content = [row for row in lines[start:i] if not row[1]]
            value = "\n".join(row[0] for row in content)
            if not value:
                gaps.append(f"{location}之前缺少有来源的过渡段")
            else:
                checked = []
                for body, _, where in content:
                    checked.append(add(body, "transition", where + "/过渡段"))
            transitions.append({"before": location, "characters": len(re.sub(r"\s", "", value)),
                                "target_characters": 300, "target_is_advisory": True,
                                "text": value, "source_checked": bool(value) and all(checked),
                                "source_locations": [row[2] for row in content]})
        seen_h2 = seen_h2 or level == 2
        previous = level
    return gaps, transitions, lines
