# 方案与边界

## 当前源代码差异

现有 Phase30 no-Samba producer 恢复版在原 FFmpeg 8.0 的固定 9921 文件上构建，关闭故障恢复与既有 SDK 的 ABI 对齐门禁不能改成 9.1 即继续使用。FFmpeg 9.1 新增上游 HEVC dovi_split（libavcodec 63），同时修改了 HEVC mp4toannexb、AVCodecParser 私有布局，以及 OHCodec 上游 RefStruct/线程初始化。

方案：独立 `tools/ffmpeg9` 候选入口读取固定 9.1 Git commit，复用 Phase28 非冲突 hunk、重建精确 Phase30 保护壳并按 9.1 API 显式移植冲突。不能把未改上游库直接当作用于本项目的 OHCodec 产物。对于 HEVC 新 BSF，保留上游重写的 parameter set 顺序、去重与边界行为，仅调整具有 SPS 情况下容器 prefix SEI 与较新 in-band metadata 的顺序；新增目标端 HDR metadata 回归仍必需。

AV3A 自定义 codec ID 放在 9.1 已有音频 ID 之后，不能平移新上游 ID。OHCodec 关闭机制不能替换成上游普通 RefStruct 在所有 token 归还后 Destroy 的逻辑（实际平台错误路径依赖独立稳定壳、代际和 Surface quarantine）。引用 9.1 部分初始化安全的 pthread helper 并保持回调撤销顺序。

## 阶段

1. 真实 host dovi_split 与源版本追踪。
2. 使用独立的 TLS-only 配方和固定 NDK；构建、审计新六库。现有 Linux 5.0 公开诊断 NDK 不是历史 API24 toolchain，也不能替代正式设备环境。
3. B 线提供 MPV v0.42.0 commit b0841e8c4d156b8403dc1876c4cbd9011eb583f3、libplacebo v7.387.0 commit 275f7dea27924cdd34ab2e6c20e448b6bc4fab65 及移植后的 OHOS/生命周期补丁，再在本仓 producer 统一重建。保留 libdovi-3.3.0 原锁（需实际核对新构建）。
4. 新八库 handoff 独立 ID `004-normal-core-ffmpeg9-dovi`；保留已有 `004-normal-core-no-smb` 不动。B/C 只在锁定真实 handoff 后更新消费者。旧 MPV 的版本化导入不允许与新 SDK 混合。
5. 在 MateTV/MatePad 按授权验收，确认设备色彩链路和恢复路径；正式 PR/合并/发布另行审批。

状态：云开发机连接失败两次；已用 GitHub 仓库读权限核对固定源、移植差异和候选文件。尚未执行目标编译或真机测试，不得标绿。Pomodoist 连接在本次环境不可用，任务暂记录于本规格，恢复时补录并回读。
