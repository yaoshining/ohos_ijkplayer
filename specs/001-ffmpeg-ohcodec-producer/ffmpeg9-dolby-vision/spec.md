# FFmpeg 9.1 / Dolby Vision P7 Producer 候选升级

- 用户 2026-12-27 批准 `ohos_ijkplayer → VidAll_Player → VidAll` 三仓并行开发、顺序集成。
- 目标：FFmpeg 9.1 保留现有 ARM64 OHCodec、生命周期、Audio Vivid、HTTPS/GnuTLS/HLS；提供 P7 BL/EL/RPU 分离以及新的完整 SDK。播放器负责双 decoder、RPU/EL 同步、libplacebo 和真实渲染。
- 基线：producer master `279aec9eb681bb8498f55237f70754eb7c3c1e87`；当前 Player 私有 SMB2 callback/no-Samba 配置，非 FFmpeg 内置 Samba。旧 x86_64 FFmpeg 8 和已有证据不变。

## Requirements

- **FR-001** 固定 FFmpeg n9.1 的实际 commit `74e4393595cf2b5857f0da925c4e0dd74ea306e5`，以 Git tree 导出、传递补丁与 SHA256 绑定，不读取可变 tag/本机旧缓存。
- **FR-002** 真正编译、安装并审计六个新 ARM64 SONAME：libavcodec.so.63、libavformat.so.63、libavutil.so.61、libavfilter.so.12、libswscale.so.10、libswresample.so.7。新旧库和头文件不得混装、重命名或伪造。
- **FR-003** 保留 HAL 硬解 token 的稳定壳、代际、回调准入/退场、Surface claim/quarantine、Stop/Destroy 恢复修复和 HDR/DV side data；升级 FFmpeg 9.1 的 parser/锁定 API。原库生命周期验收不得代替新版验收。
- **FR-004** 保留 AV3A parser/demuxer/OHCodec 音频以及新版本上游已分配的 codec ID。在无 SMB 目标中保留版本化无副作用启动 ABI。Player 的 libsmb2 继续处理 SMB，保留 TLS/GnuTLS、HLS、HTTPS、MP4/MKV/TS。
- **FR-005** 真实执行 dovi_split 四模式的 host 受控 NAL 测试、核验目标构建配置和 BSF 注册。P7 BL/EL 实际解码、色彩和 FEL 合成属于联合真实播放器回归，不能仅凭存在 BSF 声称通过。
- **FR-006** 新 SDK 完整头文件与可重定位 pkg-config、许可证、来源（Git/构建工具/静态 TLS 依赖）、ELF 导入导出审计、逐文件 SHA256、清单。候选 `formalArtifactAllowed=false`、`targetRuntimeVerified=false`，直到正式门禁和设备验证。
- **FR-007** 新 mpv 与 libplacebo 按 ABI 重新构建，保留专用 OHCodec lifecycle/recovery exports。严禁复用旧 libmpv 绑定新的 FFmpeg SONAME。
- **FR-008** P5/P8 与 SDR/HDR10/HLG、分辨率/帧率、首帧/seek/音轨字幕、关闭错误/资源泄漏、长播回归，MateTV/MatePad 无自动部署；原生 DV 显示输出另行定义。

## Acceptance

| Gate | Evidence |
|---|---|
| Source/port | Git commit + exact contexts / no historical modification |
| Host | Real bitstream filter tests, original recovery regression, new lifecycle tests |
| Cross-target | New six shared libraries; actual compiler output and verified manifest |
| Combined core | New mpv + six FFmpeg + libc++ from one build; eight-library imports and deployment |
| Target devices | Separate P5, P7 MEL/FEL, P8 sample validation; actual FEL applied vs disabled, HDR/SDR output state |
| Release | Explicit approval after CI/review and target acceptance |
