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
- [x] A06c `.pc` 实际解析通过；修复新版 Khronos/旧 OHOS Vulkan vendor ABI（B cb11340 source、双官方 header compile），第三轮完整 MPV ARM64 编译、链接、安装成功（52078672510）；旧 map 字符串断言误判路径。
- [x] A06d 独立下载失败日志实测（52081555315）：十实际静态库+LP 均由 linker 选中，fontconfig 27、libass 28、xml2 33，原路径 `pkgconfig/../../lib` 未归一。
- [x] A06e 归一精确路径、真实 argv/map/trace 成员、no-undefined 和八库 ELF / 下载后 handoff 通过（52081943134）。
- [x] A06f TV 首轮 preserve-host 初始化拒绝旧候选：6 个 host recovery ABI v2 exports 缺失。旧 artifact 17966345250 仅构建证据；不能继续设备/正式消费。根因是 B historical host-recovery 源链未纳入联合 MPV producer。
- [ ] A06g 固定 B 72701c0 实际完整 host recovery 源补丁（包含旧 terminal、代际/音频、故障归属与新候选 Pause），目标 ARM64 ABI v2 header/layout/six signatures、历史 64 public dynamic exports、新八库重新下载复验；真机 preserve-host 重测之后才能继续 P5/FEL。
- [ ] A07 三仓联合 RPU/FEL 图像 A/B、HDR 回退、Matroska/MP4/SMB/HTTPS、关闭/seek 和 SDR/HDR 长播设备验证。
- [ ] A08 真实检查结果、PR 审查和用户授权后正式交付。禁止在本开发分支自动 merge/release。

- [x] A06g preserve-host 八库真实编译/下载/64 ABI 通过（52097581927 artifact 17971674123）；TV P5/P8.1/SDR 已通过 C 轮，P7 FEL 短样片无交互停滞仍存在。
- [ ] A06h 精确旧 ohdec SHA a119940d... EOS 路径：100ms 输出超时后仍取 packet/input，可能把 post-EOS 空包当普通提交。加入总有界 output-only drain、EOF input 延迟与 generation/cancel/fault 界限，旧源 red/new mock regression；尚未证明这是 P7 真机停滞的唯一因果。
- [ ] A06i 锁定 B 4bf434b 的 pair/actual renderer observation；真实新联合八库 target/ABI及下载验证，C 10秒 MEL/FEL 匿名日志对照。
