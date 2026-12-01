"""生成评测用例集 evals/cases.jsonl（确定性，重跑结果一致）。

用例 = 文体 × 章节 × 材料变体 × 主题/负面条件组合。种子内容手工撰写，
组合按固定步长循环，保证 ≥200 条且无内容重复。评测集是静态基线：
改变组合规则时用本脚本再生成，diff 进 git 审查。

    cd backend && python tools/make_eval_cases.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OUT_FILE = Path(__file__).resolve().parents[1] / "evals" / "cases.jsonl"
TARGET_COUNT = 220

TOPICS = [
    "数字政府建设与基层治理效能",
    "政务服务一网通办的用户满意度",
    "网格化管理的运行机制与边界",
    "数字鸿沟对老年人服务获取的影响",
    "平台经济监管的执行效果",
    "社区治理中的数字工具嵌入",
    "跨部门数据共享的推进路径",
    "基层减负政策的落实情况",
    "人工智能辅助审批的试点效果",
    "公共数据开放的利用效率",
    "数字素养培训的覆盖与成效",
    "12345热线诉求数据的治理价值",
    "信用监管在市场治理中的应用",
    "智慧城市项目的可持续运营",
    "政企数据合作的风险与边界",
    "在线政务适老化改造的进展",
    "基层报表负担的成因与治理",
    "政务服务好差评制度的运行",
    "应急管理与数字化的结合",
    "村级事务数字台账的实践",
]

# 材料（facts）按章节撰写：results 要有数值，method 讲数据与变量，以此类推。
ACADEMIC_FACTS = {
    "results": [
        "模型A的F1值为0.872，比基线提高4.6个百分点",
        "试点地区办件平均时长下降23%，满意度升至91分",
        "数字工具使用强度每提高1个标准差，响应速度提升12%",
        "回归系数为0.34，在1%水平显著；组间差异为8.2个百分点",
        "覆盖率从67%提高到89%，但区县间差异仍达15个百分点",
    ],
    "method": [
        "样本为全国285个地级市2015年至2022年的面板数据",
        "数据来自省级政务服务平台日志，共约120万条办件记录",
        "变量定义为审批时长与材料齐全率，控制经济发展与人口规模",
        "采用双重差分设计，处理组为两批试点城市",
        "通过实地访谈补充平台数据，访谈对象为12个区县窗口人员",
    ],
    "literature_review": [
        "已有研究形成技术采纳与制度变迁两条解释脉络",
        "国内研究多聚焦省市级案例，县乡层面的证据不足",
        "国际文献强调制度环境对数字工具效果的调节作用",
        "测量口径不一致导致既有结论难以比较",
        "近期研究开始关注基层人员的使用行为而非系统上线",
    ],
    "discussion": [
        "效应在数字基础设施更好的地区更强，提示能力门槛的作用",
        "结果与制度互补性假说一致，单靠技术难以改变流程",
        "与已有研究相比，本研究的效应量偏小，口径更严格",
        "满意度提升可能部分来自表达渠道变化而非体验改善",
        "机制讨论需区分资源替代与流程再造两类解释",
    ],
    "limitations": [
        "数据来源单一，以平台日志为主，缺少线下窗口对照",
        "观察期只有三年，难以识别长期效应",
        "试点城市自选择进入样本，外推需谨慎",
        "满意度测量依赖问卷，存在共同方法偏差",
        "未覆盖 不使用数字工具的群体，样本存在覆盖偏差",
    ],
    "research_question": [
        "数字工具嵌入如何改变基层的责任结构与响应方式",
        "政务服务数字化的收益在不同群体间如何分布",
        "数据共享到什么程度才会改变跨部门协作行为",
        "基层数字台账是减轻了负担还是转移了负担",
        "适老化改造在多大程度上缩小了服务获取差距",
    ],
}

POLICY_FACTS = {
    "background": [
        "上级要求2024年底前高频事项全程网办率达到90%",
        "群众反映重复提交材料问题集中在不动产登记领域",
        "国家部署一体化政务服务平台建设任务",
        "本区老年人办事仍以线下窗口为主，占比约七成",
        "跨部门事项办理需要群众来回跑，年均投诉约400件",
    ],
    "measures": [
        "设立帮办代办窗口，配置专职引导员",
        "推行容缺受理与告知承诺制，压减申报材料三成",
        "建设区级数据共享交换节点，打通6个部门接口",
        "开展数字素养培训，覆盖全部社区网格员",
        "将网办率与好差评结果纳入部门年度考核",
    ],
    "implementation": [
        "已完成3264条办件记录核验，材料齐全率提升到96%",
        "共享接口联调完成，日均调用约2100次",
        "培训开展24场，覆盖网格员480人",
        "帮办代办窗口运行3个月，累计服务1100人次",
        "容缺受理清单已公布两批共58项",
    ],
    "evaluation": [
        "满意率92%，较改造前提高6个百分点",
        "投诉量同比下降18%，重复提交材料类投诉基本清零",
        "网办率达到88%，距目标还差2个百分点",
        "平均办理时长压缩至1.8个工作日",
        "老年人线上办理占比由12%升至27%",
    ],
    "recommendations": [
        "将帮办代办经费纳入年度预算，明确属地责任",
        "对未达标部门开展专项督导，限期整改",
        "扩大容缺受理范围，同步完善信用承诺约束",
        "建立数据接口运行监测通报机制",
        "针对老年群体保留线下专窗并配备引导设备",
    ],
}

NEGATIVE_POOL = [
    [],
    ["赋能", "闭环"],
    ["口径", "抓手"],
    ["赋能", "闭环", "口径", "冻结", "带宽"],
]

STRUCTURE_POOL = ["", "先报告主要结果；再比较组间差异", "先交代依据；再列措施", ""]


def _genre_facts(genre: str):
    if genre == "academic_paper":
        return ACADEMIC_FACTS
    return POLICY_FACTS


def build_cases() -> list:
    """按固定步长组合种子内容，产出 ≥TARGET_COUNT 条不重复用例。"""
    cases: list = []
    seen: set = set()
    index = 0
    genres = ["academic_paper", "policy_report"]
    # 组合总数：academic 6×5=30，policy 5×5=25，共 55 个基础组
    base = []
    for genre in genres:
        for section, facts_list in _genre_facts(genre).items():
            for facts in facts_list:
                base.append((genre, section, facts))
    # 每个基础组配 4 个变体（主题与负面条件按固定偏移轮转）→ ≥200
    variants_per_base = 4
    for genre, section, facts in base:
        for variant in range(variants_per_base):
            topic = TOPICS[(index * 3 + variant) % len(TOPICS)]
            negatives = NEGATIVE_POOL[(index + variant) % len(NEGATIVE_POOL)]
            structure = STRUCTURE_POOL[(index + variant) % len(STRUCTURE_POOL)]
            case = {
                "id": f"{genre[:4]}-{section[:12]}-{index:03d}{variant}",
                "genre": genre,
                "section": section,
                "domain": "public_management" if index % 3 else "general_academic",
                "topic": topic,
                "facts": facts,
                "negative_constraints": negatives,
                "structure": structure if genre == "academic_paper" else "",
            }
            key = json.dumps(case, ensure_ascii=False, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            cases.append(case)
            index += 1
            if len(cases) >= TARGET_COUNT:
                return cases
    return cases


def main() -> int:
    cases = build_cases()
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUT_FILE.open("w", encoding="utf-8") as fh:
        for case in cases:
            fh.write(json.dumps(case, ensure_ascii=False, sort_keys=True) + "\n")
    sections = sorted({c["section"] for c in cases})
    print(f"写入 {len(cases)} 条用例到 {OUT_FILE}；覆盖章节：{sections}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
