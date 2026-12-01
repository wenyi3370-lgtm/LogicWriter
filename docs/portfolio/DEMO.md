# 三分钟内体验 LogicWriter

演示使用真实应用和隔离的 SQLite 数据库。内容是公开随仓库分发的合成材料。可以体验资料上传、确认、手动填槽、核对和 Word 导出，无需模型密钥。

1. 在仓库根目录安装 Python 依赖，并运行隔离服务。

   ```text
   python -m pip install -r backend/requirements.txt
   python backend/tools/serve_frontend_test.py
   ```

2. 打开 [本机应用](http://127.0.0.1:8915)，使用隔离演示账号 `tester`，口令 `tester-pass-1`。在文档资料库上传下方的演示材料。在知识库选择机构文体下的类别和目标库，再打开「获取学术与机构资料」，导入已上传材料、提取并确认条目。使用「用已确认原句式填槽试写」，把公开样例的 68% 填入百分比槽，查看来源。

3. 如需复现录屏中的完整编辑与导出操作，可在另一个终端从仓库根目录运行下面的脚本。它会用登录态浏览器操作上传、确认和填槽，保存含四句原文的示例稿并在编辑器打开，下载 Word。改为 93% 后，验证终稿导出被拒绝。录屏通过附加 `--record` 生成。

   ```text
   npm install --no-save playwright@1.64.1
   npx playwright install chromium
   node frontend/tests/portfolio-demo.cjs
   ```

运行结果和示例 Word 写入 `.agents/portfolio/demo/`。合成样例的来源校验属于功能演示，独立写作测评见 [测评结果](EVALUATION.md)。

[观看录屏](logicwriter-demo.mp4) · [下载演示材料](demo-material.txt) · [查看示例 Word](demo-verified.docx) · [操作验证记录](demo-result.json)
