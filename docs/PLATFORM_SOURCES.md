# 平台资料接入

登录后打开知识库，选择细分类和目标库。展开“获取学术、机构与平台资料”，选择“导入平台原文或字幕”。可导入有权使用的原文副本。暂存、提取候选和确认使用现有知识库权限。

| 平台 | 实际读取结果 | 可导入的文件 | 完成正式平台直连所需条件 |
| --- | --- | --- | --- |
| 小红书 | 已核对开放平台入口。当前无获准的帖子、评论读取凭据 | 帖子或评论 TXT | 可读取指定内容的授权应用及该用户授权 |
| YouTube | 已实测公开视频题录。另用发布者提供的实际 SRT 完成导入 | 描述或评论 TXT，字幕或自动转写 SRT/VTT | Data API 应用凭据。平台字幕下载需要相应视频编辑权限 |
| 抖音 | 已访问开放平台。当前无授权应用或评论读取范围 | 帖子或评论 TXT，字幕或自动转写 SRT/VTT | 有权读取所选视频或评论的授权应用及该用户授权 |
| Reddit | 已实测公开帖的嵌入题录 | 帖子或评论 TXT | 获准的 Data API 访问及适用于目标用途的数据处理权限 |
| X | 已实测公开帖的作者和原文编号 | 帖子或回复 TXT | 可调用目标内容读取接口的项目和凭据 |

嵌入题录只预览平台实际返回的作者和标题。题录不进暂存区，响应中的嵌入 HTML 不显示、不保存。页面不可嵌入、限制访问或连接失败时，界面显示错误。公开题录样例为 YouTube 的 `jNQXAC9IVRw`、Reddit 的 `3cbo4m`、X 的 `20`。

帖子与评论分别导入 UTF-8 TXT，字幕和自动转写须分别标注，上传 SRT 或 VTT。每份文件上限 1 MB。输入展开后的原链接，系统保存平台 ID，去除分享和访问参数。评论保留原帖编号，字幕保留时间和解析后的字符区间。再次导入完全相同的材料会去重。正文变化生成新版本，旧版本保留在原用户和细分类下。

暂存记录保留文件哈希和原始字节。提取时先生成待确认资料、句式和词语，确认后才用于当前细分类写作。字幕候选和试写的事实槽可显示具体时间。导入状态和用户确认状态均不表示事实或元数据经过独立核验。当前只有只读预览和本地导入，外部账号、Cookie 和密钥无需填入页面。

## 实际验收

- 从 Blender 项目页面取得《Sintel》官方英文 SRT，绑定同一页面所列 YouTube 视频。在隔离数据库中导入 26 段，逐段检查解析字符位置，下载副本与原件逐字节一致，并完成资料条目的确认。SHA-256 为 `4ed7e1f1bc5ff69fe33606960e4c048ba6766237bf33b132fef76e1a92cb64b2`。[发布者下载页](https://durian.blender.org/download/) · [发布者 SRT](https://durian.blender.org/wp-content/content/subtitles/sintel_en.srt)
- 合成浏览器样例覆盖上传、时间位置、原件下载、候选确认和带来源试写。专门回归还覆盖五个平台链接规范、评论归属、两用户和两细分类隔离、重复导入，以及题录不入库。

接口为 `POST /api/v1/research/social/preview` 和 `POST /api/v1/research/social/import`。后者使用 multipart 表单。运行方式沿用隔离浏览器服务，启动后执行 `node frontend/tests/social.browser.cjs`。暂存仍写入 `workspace_records`，原有备份恢复覆盖原件、来源和用户归属。本次无需数据库迁移。

[小红书开放平台](https://open.xiaohongshu.com/) · [YouTube 字幕下载](https://developers.google.com/youtube/v3/docs/captions/download) · [抖音开放平台](https://open.douyin.com/) · [Reddit 开发者接口](https://www.reddit.com/dev/api/) · [X 公开嵌入接口](https://developer.x.com/en/docs/x-for-websites/oembed-api)
