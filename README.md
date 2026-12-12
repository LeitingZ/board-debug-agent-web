# 板卡调试助手（AI Agent）· 网站工作台

#嘉立创EDA AI生态热身赛

面向设备研发与样机调试。用户描述测试功能并上传板卡工程/导出网表，工作台输出接线映射、测试程序和配套测试接口板设计草稿。

- 在线网站 https://board-debug-agent-web.onrender.com/
- 主仓库 https://github.com/LeitingZ/board-debug-agent
- [验收状态与提交清单](CONTEST.md)

## 一次完整操作

1. 导入自己的嘉立创 EDA 导出网表，或先加载网站内置样例。内置样例是软件回归输入，不能作为用户真实工程接入证明。
2. 输入“测试 AHT20 I2C 温湿度，3.3V，读取 3 次并检查 CRC”。
3. 在模型设置中选择在线模式，填写 OpenAI 平台的模型 ID 与 API Key，再生成方案。离线模式是固定规则演示，没有调用大模型。
4. AHT20 单 I²C、3.3V 需求使用已实测的 RP2040-Zero 接线配置：VDD→3V3、GND→GND、SDA→GP4、SCL→GP5。多协议方案使用独立的接口板草稿配置，不能直接替换裸开发板接线。
5. 使用 Chrome/Edge 打开 HTTPS 网站，切到实物串口，点击“浏览器直连本机串口”并选择开发板，运行 3 次读取。云服务器列出的串口属于服务器；本机 USB 要通过浏览器直连。
6. 下载生成包。在 EDA 中核对接口板草稿后再打样。

API Key 在页面内存中保存，生成时会经本网站服务器转发至配置的模型平台。请核对网站和接口地址后填写，录屏时隐藏密钥。

## 本地启动

需要 Python 3.9+。串口后端需要 pyserial；浏览器直连使用浏览器提供的 Web Serial。

```powershell
python server.py --port 8765
```

打开 http://127.0.0.1:8765 。

## 自动验证与三个案例

```powershell
python -m unittest discover -s tests -v
node tests/test_web_serial.mjs
python verify_contest.py --output contest-results
```

Node.js 用于浏览器串口回归测试。第三条命令生成三个案例的 JSON 报告：

| 案例 | 预期 |
|---|---|
| AHT20 正常读取模拟 | 显式标记 simulation，读取通过 |
| CRC 故障模拟 | 拒绝通过，并保留错误 |
| 网表 SDA/SCL 交换 | 接线输出随输入文件改变 |

GitHub Actions 执行同样的检查并保存 contest-verification 文件。模拟案例不代表实物通信或在线模型验证。

## 功能边界

- 已有用户实测截图证明 RP2040-Zero + AHT20 连续三次读取通过；原始 JSON 报告和新版浏览器复测仍需补入验收证据。
- 浏览器与本地串口后端会核对协议版本、请求编号、完整采样数、传感器身份、温湿度数值及 AHT20 CRC 标志。超时或断开后释放浏览器串口。
- 实物页面没有电压测量能力，不将接线方案中的 3.3V 当成测量值。交互示意图也不是逻辑分析仪波形。
- 支持解析部分 .tel/.xml/.json/.epro/.kicad_pcb/.kicad_sch 数据；不同 EDA 导出版本需用真实文件验证，不能承诺任意 PCB 文件都能解析。
- 自动 PCB/原理图、BOM 与项目 JSON 均为工程草稿，未完成封装、ERC、DRC、料号和制造验证。项目 JSON 不是已验证的嘉立创 EDA 原生工程。
- RS-485、CAN、SPI、UART 的生成和模拟能力不表示已做实物验收。BMP280 尚未纳入本版采样。
