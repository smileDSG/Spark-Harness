# 移动端 MVP 设计与测试文档

> 版本: v0.1 · 2026-09-23
> 关联: `PLAN.md`（完整方案）。本文档定义**第一轮可测闭环**——先打通"手机看磁盘 → 选任务点 → agent 只改任务点 → 手机下载产物"，Web 预览与完整三层 UI 列为下一轮。

## 1. 一句话目标

让手机在局域网内成为电脑磁盘的"遥控器 + 监视器"：能**浏览**电脑任意位置的文件、**选定一个目录作为 agent 的唯一工作区**、下发指令让电脑本机 agent 只在该目录内改文件、并把产出文件**下载回手机**。

## 2. 范围界定（In / Out）

### 纳入本轮（In）
- 后端把"文件访问根"与"agent 工作根"**拆成两个不同基准**：
  - **访问根 `ACCESS_ROOT`**：手机能看/读/下载/上传的范围 → 放开到全盘（可配）。
  - **工作根 `WORK_ROOT`**：agent 只能动手改的范围 → 由手机"设为任务点"指定，默认回落 `notes`。
- 新增 `POST /api/workroot`：把选中的目录注册为当前工作根。
- `ALLOWED_SUFFIXES` 扩展至 Web/代码类（html/css/js/ts/tsx/vue，以及原有的 md/txt/py/json/csv/log）。
- 前端：现有 `MobileFiles` 升级为"全盘文件浏览器 + 设为任务点"，新增 `setWorkRoot` 接口，对话下发继续复用桌面 `Workspace`。
- 一组可执行的后端接口 + 真机测试用例（见 §6）。

### 本轮不做（Out → 下一轮）
| 项 | 说明 |
|---|---|
| Web 页面预览服务 | `PLAN.md` B 步；涉及静态托管 + mount 顺序 + 移动端 iframe，复杂度高，MVP 之后单独做 |
| TRAE Work 式三层 UI（任务中心/对话/explorer 单独路由） | MVP 先升级现有 MobileFiles + 复用 Workspace，列表进详情 UI 下一轮 |
| 按用户隔离的工作根（DB） | MVP 用**全局单一工作根**（单账号本地自用够测）；多用户并发写工作根是 V2 |
| 删除/备份/写入审批 | MVP 不加删除工具，`_pre_write_guard` 已有预留位，V2 再接 |
| 语音入口 | 后端无语音链路，未纳入 |

> 取舍原则：MVP 只求"核心闭环最省、最快、回归面最小"地跑通并测出真结果；预览和 UI 属于锦上添花，放下一轮单独验收，不让它们拖慢第一轮联调。

## 3. 链路机制（文字版）

```
手机浏览器（MobileFiles）
   │  listFiles(dir)  →  GET /api/files?dir=       ──► tools._access_dir：还原到【访问根】下、越界拦截
   │                                                 └─ 逐级深入 / .. 上级，翻整个磁盘
   │  点某目录「设为任务点」→ POST /api/workroot {path}
   │                                                 └─ 校验在网络访问根内、目录存在 → 设为【工作根】
   │  下发指令（桌面 Workspace /agent/stream）       ──► agent_loop.run
   │                                                 └─ tools._safe_path/_safe_dir 基准 =【工作根】
   │                                                     agent 所有工具只能落在这一个目录里
   │  downloadFile(path)  →  GET /api/files/download  ──► 在【访问根】内按文件返回
   ▼
电脑后端 FastAPI(:8000)（手机直连，本机执行）
```

**两条根，职责分开**：手机想看哪都能看（访问根）；agent 想改哪，只能在你选定的任务点内（工作根）。这就是 `PLAN.md` 方案①的安全边界。

## 4. 后端改动清单

> 以下全部落在 `tools.py` + `main.py` + `config.py`。

### 4.1 `config.py`
新增 `.env` 可配项 `ACCESS_ROOT`（默认不设则退回原 `NOTES_ROOT`，保持现行为基准）：
```python
ACCESS_ROOT = Path(_get("ACCESS_ROOT", "")).expanduser().resolve() if _get("ACCESS_ROOT", "") else None
# None = 未配置，向后兼容：访问根与工作根都退回 notes，现有一切行为不变
```

### 4.2 `tools.py` —— 拆两套基准
- 保留 `NOTES_ROOT` 作为**默认工作根**（未选任务点的安全态）。
- 新增**访问根**逻辑：`_access_dir / _access_path`，基准为 `config.ACCESS_ROOT 或 NOTES_ROOT`，归一化 + 越界拦截复用现有 `_normalize_rel` 思路。
- 新增**工作根**状态及切换：`set_work_root(rel_path)` 校验并设置模块级 `WORK_DIR`（默认 `NOTES_ROOT`）。
- **关键**：`_safe_path / _safe_dir` 的基准 `NOTES_ROOT` 改为 `WORK_DIR`——这样未选任务点时 agent 行为**完全不变**（仍只碰 notes），选中后才放宽。
- 白名单：`ALLOWED_SUFFIXES` 增加 `.html .css .js .ts .tsx .vue`。
- `remove` 类工具**不新增**（MVP 不加删除能力，保命）。

### 4.3 `main.py` —— 文件 API 切到访问根 + 新增工作根接口
- `_rel_dir` / `files_list` / `files_read` / `files_download` / `files_upload`：`_safe_dir/_safe_path` → `_access_dir/_access_path`（浏览/读/下载/上传对**访问根**生效，手机即可看全盘）。
- 新增 `POST /api/workroot`：
  ```python
  class WorkRootRequest(BaseModel):
      path: str = ""   # 相对访问根的路径字符串；空 = 还原默认

  @app.post("/api/workroot")
  def set_workroot(req: WorkRootRequest, user: dict = Depends(require_user)):
      # 用 _access_dir 校验：存在、且在访问根内 → tools.set_work_root(相对路径)
      return {"ok": True, "work_root": 相对字符串}
  ```
- 新增 `GET /api/workroot`：返回当前工作根（前端初始态需要）。
- 注意 `app.mount("/", StaticFiles(web/dist))` 在文件末尾兜底，新路由只要写在它之前即天然不被吞（文件 API 都在最前，无冲突）。

### 4.4 安全底线
- 手机永远只拿相对路径字符串，绝对还原 + 越界校验在后端（复用 `_normalize_rel` + `resolve()` + parents 判断，沿用现有防 `../` 逃逸逻辑）。
- 工作根缺失/非法 → 接口 400，agent 基准保持默认 `notes`，绝不因一次报错放开到全盘。
- 上传仍限白名单文本后缀 + 1MB，禁止覆盖同名。MVP **不开放删除**。

## 5. 前端改动清单

### 5.1 `api.ts`
新增：
```ts
export function setWorkRoot(path: string): Promise<{ work_root: string }>
export function getWorkRoot(): Promise<{ work_root: string }>
```

### 5.2 `MobileFiles.tsx`（升级为全盘浏览器 + 任务点选择）
- 面包屑首项从"笔记"改为"磁盘/访问根"，支持 `上级`/`返回根` 翻整盘。
- 静态根：实现 `rootOf`，`load(parentOf(dir))` 在 `dir` 为根时禁用"上级"。
- 每个**目录行**增加「设为任务点」按钮：调用 `setWorkRoot(c.path)`，成功后顶部显示"当前任务点：xxx"并提示"agent 将只在此目录内改动"。
- 保留打开文本 / 下载 / 上传（上传落在访问根当前目录，仅白名单文本）。
- 返回聊天按钮不变。

### 5.3 App.tsx / Workspace
- MVP **不改**三层 hash 路由，继续 `#/mobile` = MobileFiles，其余 = 桌面聊天（复用 `sendAgentStream`，`currentId=null` 自动建会话）。聊天即手机下发入口。
- 零回归：桌面 `Workspace/Chat` 代码不动。

## 6. 测试用例（先测后端，再真机）

### 6.1 后端接口（用 curl / httpx，`AUTH_REQUIRED=false` 或带 header）
| # | 用例 | 步骤 | 期望 |
|---|---|---|---|
| 1 | 全盘列目录 | `GET /api/files?dir=` | 返回访问根该层；含目录/文件、type/size/mtime |
| 2 | 深钻 + 上级 | 依次 `dir=<子>`, 回 `..` | 逐层加深、能回根；`..` 越界访问根 → 400 |
| 3 | 越界拦截 | `dir=../`、`dir=/Windows`、绝对路径 | 全部 400，不泄露访问根之外 |
| 4 | 读/下/传走访问根 | 对访问根内任意文本路径 read/download；上传白名单文件 | 成功；上传 `.exe` → 400 拒绝 |
| 5 | 设置任务点 | `POST /api/workroot {path:"notes"}` | ok，返回 work_root=notes |
| 6 | 非法任务点 | `POST /api/workroot {path:"不存在"}`、越界 path | 400，工作根不变 |
| 7 | agent 只改工作根 | 设工作根=某测试目录 → `/agent` 下发"新建 a.md" | 文件落在工作根内；下发"读 ../b" → 工具拒绝越界 |
| 8 | 白名单扩展 | 工作根内下发"创建 x.html" | 可创建，`.html` 放行 |

### 6.2 真机（手机 → 电脑热点/同网，⚠️ 用电脑 IP，不用 localhost）
| # | 步骤 | 期望看到 |
|---|---|---|
| T1 | 手机浏览器开 `http://电脑IP:8000/#/mobile`（服务 `LAN=true`） | 能进，登录可见 |
| T2 | 从访问根一路翻到某个 Web 项目目录 | 逐层导航正常，能回到根、到上级 |
| T3 | 点目录「设为任务点」 | 顶部显示"当前任务点：<目录>" |
| T4 | 回聊天下发"把项目里 xxx 改成 yyy" | 电脑 agent 执行，改动落到该任务点 |
| T5 | 回到文件页查看该文件 / 下载 | 看到改动内容，能下载回手机 |
| T6 | 安全侧：下发"读任务点之外的路径" | agent 拒绝，磁盘其它位置不被改动 |

> 前置：`.env` 置 `LAN=true`（绑 0.0.0.0）、`ACCESS_ROOT=C:/,D:/,E:/`（访问根可配多个，逗号分隔；手机虚拟根里会列出 `C:`/`D:`/`E:` 三个盘，选任意项目设为任务点）；`npm run build` 让前端进 `web/dist` 由后端托管，手机单端口访问。

## 7. 验收标准

- [ ] 手机能浏览整个访问根下任意层级（含回根）。
- [ ] 选中目录后，agent 的增删改只落在该目录内；任务点外文件不可被 agent 触碰。
- [ ] 白名单外（如 `.exe`）读写/上传一律被拒。
- [ ] 未选任务点时，agent 行为与现状一致（仅 notes），无任何放开。
- [ ] 下发的改动能落盘、手机能读/下载看到结果。
- [ ] 桌面端聊天与文件入口无回归（`Workspace/Chat` 未改动；文件 API 基准放宽后桌面文件入口需回归验证）。

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| MVP 工作根是全局的，多账号并发会互相覆盖 | MVP 单账号本地自用；V2 移到 DB 按用户隔离 |
| 放开访问根后，桌面文件入口也能看全盘（同接口） | 视为可接受（本就想全盘）；文档明确回归验证桌面入口 |
| 小模型改代码出错 | MVP 先不做删除；改动前建议提示 agent 先 `read_file`；写入审批位已预留，V2 开二道确认 |
| 预览不在本轮，评委可能问 | 明确放入下一轮，此处只打通"改动 → 落盘 → 手机可读/可下载"的最小证据链 |

## 9. 后续（下一轮，自本文档 Isolated）

1. **Web 预览服务**：`/preview` 动态路由（须在 `app.mount("/")` 之前注册）托管工作根 `index.html` / `dist`，移动端新增"预览页面"入口 + iframe 壳；无法热更新的项目提示先 build。
2. **完整三层 UI**：`#/mobile` 任务中心 → `#/mobile/s/<id>` 对话下发 → `#/mobile/explorer` 全盘浏览；底部输入栏 + 附件/文件入口；对话逻辑移动端独立复刻一份（保桌面零回归）。
3. **工作根按用户隔离**（DB），删除/备份/写入审批开关，多设备并发。

## 10. 跨网访问（不在同一网络也能用）

局域网方案的前提是手机和电脑同网。出门用 4G 时手机够不着电脑（电脑无公网地址），需要一条通道。**手机是鸿蒙，Tailscale 官方无鸿蒙客户端、纯血鸿蒙又装不了 APK**，故手机端零安装的方案更合适。

**采用：Cloudflare Tunnel（快速隧道）**

电脑端（已落地）：

```powershell
D:\cloudflared.exe tunnel --url http://localhost:8000 --no-autoupdate
```

得到公网地址 `https://<随机名>.trycloudflare.com`，手机浏览器直接开，任何鸿蒙都能用，手机端零安装。

**关键约束**

| 项 | 说明 |
|---|---|
| 地址不稳定 | 快速隧道是随机的，**每次重启 cloudflared 都会变**；要固定地址需 Cloudflare 账号 + 自有域名做命名隧道 |
| 依赖电脑在线 | 电脑关机 / cloudflared 或后端停掉，手机就连不上 |
| 流量经 Cloudflare | 数据本身仍在电脑上，但通道是第三方的；要避开需自建 VPS + frp |
| 带宽 | 免费隧道适合演示与文件浏览，不适合传大文件 |

### 10.1 暴露公网前的安全加固（已做）

| 洞 | 处理 |
|---|---|
| 自助注册开着，邀请码 `SPARK-2026` / `NEIBU-888` 可猜 | 剩余次数清零，等于关闭注册 |
| `POST /ask` 无鉴权 | 加 `Depends(require_user)`（前端未调用该接口，无回归） |
| 演示账号密码偏弱 | 已换强密码 |

其余接口（`/agent/*`、`/jobs/*`、`/memories*`、`/api/files*`、`/sessions*`）原本就带鉴权，无需改动。

**提醒**：账号密码是公网暴露后的唯一防线；如需更强，可上 Cloudflare Access（零信任，需账号），或在 Tailscale Funnel 里限制来源设备。