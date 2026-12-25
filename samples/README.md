# 模拟测试包说明

本目录的文件由 `make_samples.py` 生成，**只含占位文本与随机填充数据，不是真实游戏文件**，请仅用于测试 SPT Deploy Studio 的部署流程。所有 `.exe` / `.dll` 都是普通文本文件，**不要实际运行**（尤其是「部署完成后启动 SPT.Server.exe」选项请保持不勾选）。

## 文件清单

| 文件 | 用途 |
| --- | --- |
| `1.3.5.1.48982.zip` | 模拟客户端压缩包，含 `EscapeFromTarkov.exe` 与约 6 MB 占位资源（不含 Fika 插件，需单独选 Plugin 包） |
| `SPT-BLEEDINGEDGEMODS-5.0.0-48982-64eb88e-20261215.zip` | 模拟服务端压缩包，含 `SPT_Runtime/SPT.Server.exe`、`http.json`、`server.json`、`fika.jsonc`、`HeadlessConfig.json`、`Start_headless_*.ps1`、启动器 `config.json` |
| `Fika.Release.2.2.6-demo.zip` | **Fika Plugin**：客户端插件 zip，含 `BepInEx/plugins/fika/Fika.Core.dll` |
| `Fika.Server.Release.2.2.6-demo.zip` | **Fika Server**：服务端 Mod zip，含 `SPT/user/mods/fika-server/package.json`（版本 `2.2.6`，与 Plugin 对应） |
| `Fika.Headless.2.2.6-demo.zip` | **Fika Headless**：无头插件 zip，含 `BepInEx/plugins/fika/Fika.Headless.dll` 与 `FikaHeadlessManager.exe` |
| `Fika.3.0.0-spt5.0.48982-demo.zip` | 旧版 Fika 合并包（兼容测试） |
| `Fika.Core-Fix1.3-48982.dll` | 模拟修复 DLL，测试自动备份并替换 `BepInEx\plugins\fika\Fika.Core.dll` |
| `Fika-Installer.exe` | 模拟官方安装器占位文件，测试复制到游戏根目录 |

## 推荐测试顺序

建议基础目录用纯英文路径，例如 `C:\Users\admin\Desktop\project\spt-deploy-studio\test_out`（不要有中文）。应用会自动在基础目录下按**客户端压缩包文件名**建立版本子目录，例如选 `1.3.5.1.48982.zip` 时实际部署到 `...\test_out\1.3.5.1.48982`，界面上会实时显示最终路径。

1. **单机离线部署**
   - 客户端：`1.3.5.1.48982.zip`
   - 服务端：`SPT-BLEEDINGEDGEMODS-5.0.0-48982-64eb88e-20261215.zip`
   - 基础部署目录：`...\test_out`（实际部署到 `...\test_out\1.3.5.1.48982`）
   - 点「开始单机部署」，观察右侧 10 步进度与日志，结束后查看 `1.3.5.1.48982\SPT部署说明.txt`

2. **局域网版 Fika · 服务端 + Headless（PC A）**
   - 客户端/服务端同上，基础目录 `...\test_out`（实际部署到 `...\test_out\1.3.5.1.48982`；若想与客户端分开可另选基础目录如 `...\test_out\Host`）
   - 本机 IP 会自动探测并填入（可改成 `192.168.1.45` 模拟），无头显示名默认 `Headless-1`
   - ① Fika Plugin 选 `Fika.Release.2.2.6-demo.zip`，② Fika Server 选 `Fika.Server.Release.2.2.6-demo.zip`（界面会显示「✓ 版本对应：2.2.6」），③ Fika Headless 选 `Fika.Headless.2.2.6-demo.zip`；修复 DLL 可选 `Fika.Core-Fix1.3-48982.dll`
   - 保持「自动完成 Headless 配置」与「创建无头副本」勾选；可取消「自动放行防火墙 TCP 6969」避免修改系统防火墙
   - 部署后检查：`http.json` 的 `backendIp`、`fika.jsonc` 的 `forceIp`/`amount`/`generate`/`aliases`、`Start_headless_*.ps1`、根目录 `HeadlessConfig.json`、`.spt_deploy_bak` 备份，以及同级 `1.3.5.1.48982-Headless` 无头副本（其中 `Fika.Headless.dll` 已启用并有 `Start_Headless.bat`）

3. **Fika 局域网客户端（PC B）**
   - 客户端同上，服务端可选（用于提取启动器），基础目录 `...\test_out\Client`（实际部署到 `...\test_out\Client\1.3.5.1.48982`）
   - 远端 IP 填第 2 步的 IP（如 `192.168.1.45`）
   - Fika Plugin 选 `Fika.Release.2.2.6-demo.zip`（客户端只需 Plugin 包），修复 DLL 可选
   - 部署后检查 `SPT\user\launcher\config.json` 中的地址是否变成远端 IP

4. **环境检测与 IP 重配**
    - 切到「环境检测与工具」，可看到 7-Zip、.NET 10、本机 IPv4 检测结果
   - 选第 2 步实际部署的 `...\1.3.5.1.48982` 目录，填另一个 IP（如 `192.168.1.99`），点「应用 IP 配置」，验证配置文件被原地改写且不重新解压

## 已预置的一份演示结果

`test_out\EFT-Demo\1.3.5.1.48982` 与同级 `1.3.5.1.48982-Headless` 是用上述模拟包跑完「局域网版 Fika · 服务端 + Headless」流程的结果，可直接打开查看 `SPT部署说明.txt`、被改写的 `http.json` / `fika.jsonc` / `Start_headless_*.ps1`、`.spt_deploy_bak` 备份以及无头副本的 `Start_Headless.bat`；不需要时可整个删除 `test_out`。

## 重新生成

```powershell
poetry run python samples/make_samples.py
```
