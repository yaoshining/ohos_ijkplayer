# 任务状态

- [x] A01 对齐 9.1 精确提交与六库 ABI、现有 no-Samba 组合和 Player 依赖。
- [x] A02 独立移植方案：准确匹配 Phase28/Phase30、9.1 parser、OHCodec 初始化、HDR SEI 顺序，保存新 ABI 生产入口。
- [x] A03a 新源树 CI 从固定 n9.1 成功生成（run 52072017764 的固定上游并严格移植步骤）。
- [x] A03b host 原生 `dovi_split` Annex-B/hvcC 共 8 模式通过（52072446443、52073494916）。
- [x] A04 独立 OpenHarmony ARM64 TLS/OHCodec 诊断 SDK 实际编译、ELF 与哈希通过（52072446443；旧流程 merge SHA 是诊断，不作为稳定输入）。
- [x] A05a 新源 exact OHCodec 切片 ASan/UBSan 生命周期和部分 pthread 初始化测试通过（52073494916 host job 161013439539）。
- [x] A05b head checkout ARM64 重复构建/下载后验证（52073494916、52074582260），6 个 ELF SHA256 完全相同；旧产物曾漏检 pkg-config 实际 root，新增真实解析门禁。
- [ ] A05c HDR metadata/AV3A 真机；旧设备记录不继承。
- [x] A06a 联合入口固定 MPV 0.42/libplacebo 7.387、B 32d3b14 源移植（B source check 52073859138）、未修改 Phase18 固定 source 与目标 overlay、从源码重建十静态依赖。
- [x] A06b 同一 SDK 重建十依赖、FFmpeg 六库及 libplacebo 7.387 真正目标编译通过（52074582346）；MPV 首轮编译因 `.pc` literal include/lib 根未重定位而失败。
- [ ] A06c 修复 `.pc` 全字段与真实 pkg-config 门禁后重新真实编译 MPV、八库 ELF 和下载 handoff。
- [ ] A07 三仓联合 RPU/FEL 图像 A/B、HDR 回退、Matroska/MP4/SMB/HTTPS、关闭/seek 和 SDR/HDR 长播设备验证。
- [ ] A08 真实检查结果、PR 审查和用户授权后正式交付。禁止在本开发分支自动 merge/release。
