"""服务层：写作链路的五个核心模块 + 辅助能力。

每个模块一个文件，彼此不互相 import 私有符号：
- planner             Writing Logic Planner
- language_engine     Attested Language Engine
- drafter             Draft Writer
- linter              Writing Linter
- reviser             文本修订
- negative_constraints Negative Constraints
- provenance          Language Provenance
- correction_memory   Correction Memory
- pipeline            链路编排
"""
