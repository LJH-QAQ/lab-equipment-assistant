# 实训室设备借用与归还管理助手

V1.1R 信通实训室版 · 个人工程考核初版。

值班老师把同学的话交给 AI 整理成借用草案，人工核对后办理借出；归还以点收为准。
交接时能查到哪些设备还在外面、谁借的、约定哪天还；也能按设备查以前借给过谁、
什么时候借走、实际什么时候点收。

## 环境

Python 3.12（开发与验证使用 3.12.2）。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## 配置课程模型（可选）

```powershell
Copy-Item .env.example .env
```

在 `.env` 填入 `COURSE_BASE_URL`（到接口根路径，不含 `/chat/completions`）、
`COURSE_API_KEY`、`COURSE_MODEL`。

不填写也能运行：整理改用离线规则替身，页面会提示“未使用模型”，结果必须人工核对。
模型调用失败或返回内容无法解析时，不会当作整理成功，会明确降级为离线草案并说明原因。

## 准备数据

参考资料在 `data/reference/`：

| 文件 | 用途 |
|---|---|
| 设备台账.csv | 资产编号认实物；型号可重复；归位位置不代表现在是否在柜 |
| 借用登记簿.csv | 每行一笔借还；点收两栏为空表示尚未确认收回；约定归还日为空表示没有约定 |
| 交班便笺.txt、实训室群聊.txt | 只提供线索，不导入 |

生成数据库（默认写入 `data/lab.db`，不进 Git）：

```powershell
python scripts/prepare_data.py                 # 按交接账建库
python scripts/prepare_data.py --borrow-rb04   # 另外把 RB-04 借出，保持在外
```

软件默认读写 `data/lab.db`。练习时另建副本，用环境变量指向它启动，
避免把练习记录混进交付账：

```powershell
python scripts/prepare_data.py --db data/lab_dev.db
$env:LAB_DB_PATH = "data/lab_dev.db"
python app.py
```

数据库为空时，页面顶部会提示先到「数据导入」建账。

也可以打开软件「数据导入」页导入：默认读 `data/reference/`，或上传另外两份同表头 CSV。
导入按资产编号、登记页码行号更新，重复导入不会产生重复记录；软件里新办的借还没有
登记行号，不会被覆盖。

## 启动

```powershell
python app.py
```

浏览器打开 http://localhost:8501。

页面：交接概览 / 办理借出 / 办理归还 / 设备与历史 / 全部登记 / 数据导入。
侧栏可以调整当前值班时间（默认取交接时点 2026-12-18 17:00），用于判断逾期。

## 业务规则

- 老师实际交付才记借出，实际点收才记归还，两次都留时间；
- 一件设备未收回，不能再次借出；
- 约定日期到了、同学在群里说还了，都不自动改账，必须点收；
- 约定归还日可以没有（按“未约定”办理）；
- 归还后可以再借，旧记录继续可查；
- 借出时间不能晚于点收时间，约定归还日不能早于借出日。

## 复跑验证

```powershell
python -m unittest discover -s tests -v
```

16 个用例，覆盖：参考资料导入数量与交接在借清单、逾期与未约定归期、
未收回不能再借、台账外编号拒绝、点收时间校验、归还后再借与历史、
导入幂等与资料校验、离线整理、型号对应多件时必须指定编号、模型失败降级标注、
归还识别与在借清单匹配。

## 尚未验证

- 真实课程模型已在本机实测一次：原话“周乐恒想借一块 ESP32，编号 DK-01，做串口调试，
  下周一还”整理为 DK-01 / 周乐恒 / 串口调试 / 2026-12-21。其他说法、超时和并发场景
  未逐一实测；自动测试仍使用离线替身和模拟失败，不依赖网络。
- 只按参考资料的两份 CSV 表头验证过导入；教师换用其他资料时的字段差异未实测。
- 界面只在本机浏览器确认主要页面渲染，未做移动端和多浏览器适配。

## 本版取舍

- 界面采用 NiceGUI（Quasar + Tailwind 组件），数据用 SQLite + SQLAlchemy；
  业务、AI、导入与界面分层，界面层可替换，规则与测试不受影响。
- AI 只生成草案，不直接写账：核对成本低，且整理失败不会污染登记簿。
- 离线规则替身保留：没有模型凭据时仍能验证导入、借还、查询等工程逻辑，
  但界面和测试都标明“未调用模型”（测试可脱离网络复跑）。

## 目录

```
app.py                 NiceGUI 页面（python app.py 启动）
services.py            借还规则、导入、交接概览
ai.py                  课程模型调用、离线规则、草案校验
database.py            SQLAlchemy 模型（设备台账 / 借用登记 / 设置）
schemas.py             草案数据结构与交接时点
scripts/prepare_data.py  生成数据库
data/reference/        参考资料（虚构教学数据）
tests/test_rules.py    自动验证
```

`.env`、`*.db`、`data/uploads/` 不进 Git；运行数据库由 `scripts/prepare_data.py`
或页面导入生成。
