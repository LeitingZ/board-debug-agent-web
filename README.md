# 板卡调试助手 · AI 软硬件协同生成工作台 (Web UI)

在线工作台：https://board-debug-agent-web.onrender.com/

#嘉立创EDA AI生态热身赛

面向 **嘉立创 EDA AI 生态赛 / [LeitingZ/board-debug-agent](https://github.com/LeitingZ/board-debug-agent)** 打造的浏览器交互工作台。

## 核心功能

1. **双输入驱动**：
   - **板卡 PCB / EDA 文件解析**：支持上传 **嘉立创 EDA (`.epro` / `.json` / `.tel`)**、**KiCad (`.kicad_pcb` / `.xml` / `.kicad_sch`)**，自动提取板卡尺寸、器件焊盘、网络与接口总线，并自动排查 `SDA/SCL 反接`、`缺少 GND/VTref`、`缺少上拉/120Ω 终端电阻` 等工程隐患。
   - **测试功能需求描述**：自然语言输入需测试的总线、传感器、采样次数、间隔与电平（如 AHT20、TMP117、RS-485 Modbus RTU、CAN、SPI、UART）。
2. **AI Agent 双输出**：
   - **软件输出 · 测试程序**：生成符合 `CDC-PROTOCOL.md`（USB JSON-line v1）的 `RP2040-Zero` MicroPython 固件（`firmware/main.py`、`firmware/protocol.py` 及对应总线驱动）与上位机自动化测试脚本（`host_test.py`）和单元测试。内置 **USB CDC 仿真运行器**，支持一键故障注入验证。
   - **硬件输出 · PCB 设计**：生成可直接在浏览器缩放/点选检查的 **2D 多层交互式 PCB**、**原理图连接框图**、含立创商城（LCSC）推荐料号的 **BOM 清单 (`bom.csv`)**、**KiCad PCB/原理图 (`.kicad_pcb` / `.kicad_sch`)** 与 **嘉立创 EDA JSON (`jlc_eda_pcb.json`)**，支持打包 `.zip` 一键导出。

## 快速启动（零外部依赖，仅需 Python 3.9+）

```powershell
python server.py --port 8765
```

启动后在浏览器访问 `http://127.0.0.1:8765`。

## 运行自动化测试

```powershell
python -m unittest discover -s tests -v
```
