# astrbot_plugin_meme (meme-cli AstrBot 原生插件)

纯 Python 实现的 [The-Astral-Express-Family/meme-cli](https://github.com/The-Astral-Express-Family/meme-cli) AstrBot 原生插件，零 Node.js 依赖，与 TypeScript 端共用同一 SQLite Schema（`application_id=0x4d454d46`，`user_version=3`）。

## 核心能力

- **群聊原生旁路采集**：直接解析 AstrBot 结构化消息段（`Plain` / `Reply`），使用 `<platform>:<group_id>`（基于 `event.get_group_id()`，兼容隔离对话模式）避免跨平台群号碰撞，内存攒批（默认 200 条 / 30 秒，卸载强制刷盘）直写 SQLite 原始湖。
- **自动识别与接梗**：每群维护最近 10 条环形缓冲，在 `on_llm_request` 时自动运行 4-Tier 匹配（字面 / 骨架 / 连续语音 / 交互梗），通过 `req.extra_user_content_parts` 临时块注入紧凑玩梗卡（不破坏提示词缓存）。
- **群聊极简只读 LLM 工具**：仅暴露 `meme_lookup` 与 `meme_search` 两个只读工具，绝不向普通群聊暴露写库接口。
- **管理员冲浪与策展闭环**：支持 `/meme status`、`/meme show`、`/meme check`、`/meme surf [local]`（单例防重入后台任务 + `terminate()` 安全取消）、`/meme ban`、`/meme allow`、`/meme add`、`/meme iterate`、`/meme rebuild_phonetic`。
- **跨语言读音引擎护栏**：自动识别 `kv_meta.phonetic_engine`（`ts:pinyin-pro` vs `py:pypinyin`）；挂载 TS 端生成的 `.db` 时自动忽略预计算 `compiled_readings` 回退本端运行时计算，亦可通过 `/meme rebuild_phonetic` 单事务重建派生读音缓存。

## 安装方式

在 AstrBot WebUI「插件管理」中直接安装本插件（或克隆到 `AstrBot/data/plugins/astrbot_plugin_meme/`），AstrBot 会自动安装 `requirements.txt` 中的纯 Python 依赖。

## 配置说明

在 WebUI 插件配置页可调整：
- `db_path`：留空默认存储在 `data/plugin_data/astrbot_plugin_meme/meme.db`；可填写已有 TS 端 `.db` 路径实现直接挂载。
- `group_allow`：白名单群号（留空为全部群；支持纯群号或 `<platform>:<group_id>`）。
- `auto_lookup` / `phonetic_strength`：控制自动预查与语音近音匹配强度 α。
- `bili_sessdata`：可选 B 站 Cookie，用于 `/meme surf` 完整评论区采样。
