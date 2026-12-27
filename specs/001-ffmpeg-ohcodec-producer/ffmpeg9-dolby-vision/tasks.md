# 任务状态

- [x] A01 对齐 9.1 精确提交与六库 ABI、现有 no-Samba 组合和 Player 依赖。
- [x] A02 独立移植方案：准确匹配 Phase28/Phase30、9.1 parser、OHCodec 初始化、HDR SEI 顺序，保存新 ABI 生产入口。
- [x] A03a 新源树 CI 从固定 n9.1 成功生成（run 52072017764 的固定上游并严格移植步骤）。
- [ ] A03b host 原生 dovi_split BL/EL/RPU 四模式测试；首轮库编译成功但 Annex-B 合成测试体长度失败，修正封装并扩展 hvcC 对照，等待独立复检。
- [ ] A04 独立 OpenHarmony ARM64 TLS/OHCodec SDK 编译、导出/导入与产物逐项哈希。
- [ ] A05 新来源真实重复构建、重新执行新版实际 OHCodec 生命周期回归与 HDR metadata/AV3A 测试；旧设备记录不继承。
- [ ] A06 B 线 MPV/libplacebo/FEL 移植后，producer 按新 ABI 编译、核对八库与完整 handoff。
- [ ] A07 三仓联合 RPU/FEL 图像 A/B、HDR 回退、Matroska/MP4/SMB/HTTPS、关闭/seek 和 SDR/HDR 长播设备验证。
- [ ] A08 真实检查结果、PR 审查和用户授权后正式交付。禁止在本开发分支自动 merge/release。
