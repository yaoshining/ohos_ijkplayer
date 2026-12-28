# FFmpeg 9.1 OHOS / Dolby Vision 候选 SDK

此独立入口不改写 FFmpeg 8 基线、旧库/历史证据或生产安装。目标为 ARM64 真实新 ABI，延续正常核心的 no-Samba 配置：Player 自己处理 SMB，FFmpeg 保持 GnuTLS/HTTP/HLS 和兼容的 SMB 初始化符号。上游 `dovi_split` 能拆分 P7 NAL，不代表硬解增强层、RPU 色彩还原或原生 DV 输出已经验收。

## 开发

需要 Python 3.12、Git、patch、make、pkg-config；目标编译需要 OpenHarmony NDK 及旧 TLS 配方所需工具。CI 使用之前固定的公开 5.0 Linux NDK 作为诊断工具链，不能当作历史 API24 或正式 DevEco 26 工具链。

```sh
git init --bare /tmp/ffmpeg9-git
git -C /tmp/ffmpeg9-git fetch --depth=1 https://github.com/FFmpeg/FFmpeg.git 74e4393595cf2b5857f0da925c4e0dd74ea306e5
python3 -B tools/ffmpeg9/port.py --ffmpeg-git /tmp/ffmpeg9-git --output /tmp/ffmpeg9-src
python3 -B tools/ffmpeg9/build.py --ffmpeg-git /tmp/ffmpeg9-git --ndk /path/to/native --output /tmp/ffmpeg9-sdk --jobs 8
```

输出目录必须不存在并位于 producer checkout 外。构建使用独立 TLS-only sysroot、固定 Git 源快照，不依赖 FFmpeg 8 产物或已有工作树。每次从源码端严格导入已冻结 Phase28/Phase30 实现；`manual-edits.json` 仅包含核对 FFmpeg 9.1 上游 API 后的显式适配，不 fuzzy apply。任何冲突失败即停止。

`/tmp/ffmpeg9-sdk/sdk` 候选准备完成后按外部已审核的 manifest SHA-256 校验：

```sh
python3 -B tools/ffmpeg9/verify-sdk.py --sdk /tmp/ffmpeg9-sdk/sdk --manifest-sha256 PINNED_SHA256 --producer-commit PINNED_COMMIT --ndk /path/to/native
```

CI 固定 checkout PR head SHA（不使用临时 merge SHA），SDK 上载后再从 Actions 下载，在独立目录核对压缩包 SHA256、manifest 与六库完整 ELF 审计。源码生命周期用 ASan/UBSan 跑已迁移后的真实 OHCodec 代码切片与真实 9.1 pthread helper，HarmonyOS APIs 仍为测试替身，不能替代真机。

实际输出六个新的 regular SONAME 文件（不含旧 ABI 和构建期链接别名），匹配 9.1 公共 API 头文件、直接链接精确 SONAME 的 pkg-config、GPLv3/依赖许可、源码和构建配置、ELF 版本化导出/导入审计及逐文件 SHA256。不得只升级头文件、链接旧 ABI 或重新命名旧 `.so`。

## 边界

- 旧 Phase30 真实设备验收仍仅证明 FFmpeg 8；保留恢复架构不等于新版生命周期已验收。
- 新版 host 在 Annex-B 与 hvcC 两种封装各运行四种真实 `dovi_split` 模式只证明 BL/EL/RPU NAL 分离。目标 ARM64 SDK 编译、实际设备硬解、MPV FEL 渲染分别验证。
- 生成的 SDK 是六库开发候选：`formalArtifactAllowed=false`、`targetRuntimeVerified=false`。后续按同一 FFmpeg 9.1 ABI 重建 MPV + libc++，形成新八库 handoff；不得复用旧 MPV。候选未通过完整联合门禁前不得直接集成稳定版。

[规格、计划和任务](../../specs/001-ffmpeg-ohcodec-producer/ffmpeg9-dolby-vision/spec.md)

## 联合八库候选（独立 CI，非正式产物）

`.github/workflows/ffmpeg9-combined.yml` 复用未修改的 Phase18 source/目标 overlay、Linux SDK 与 Rust 离线构建配方。从源码重新构建十静态依赖（含 libdovi 3.3.2），锁定 MPV 0.42 和 libplacebo 7.387 精确提交/子模块及 VidAll_Player 的四个源补丁（包括新版 Khronos Vulkan-Headers 与旧 OpenHarmony native buffer ABI 的显式兼容）。FFmpeg 9.1 与 MPV 使用同一个 Phase18 diagnostic SDK，不把公开 SDK 的六库与旧 MPV/旧 libc++ 拼接；libplacebo 静态链接、同 SDK 编译器实际选择的 libc++ 与锁中摘要核对。

`combined.py` 实际构建和审计 8 个 SONAME，校验 terminal/opaque OHCodec、新 ABI 与十个静态链接输入；`verify-combined.py` 独立验证产物与下载后摘要。候选 ID `004-normal-core-ffmpeg9-dovi`，`formalArtifactAllowed=false`，与历史 004 隔离。真机、图像 A/B、正式工具链身份与完整许可证认证仍未完成。

### Preserve-host ABI v2（TV 首测发现的阻塞）

旧候选 17966345250 的 MPV 缺宿主存活恢复的 6 个真实动态符号；尽管八库摘要及 ELF 通过，TV preserve-host 初始化正确拒绝，旧候选仅为构建证据。新候选固定 B 72701c0 的完整宿主恢复链并维护旧 source contract。公开头须来自实际编译的 common/host_recovery_api.h；ARM64 Clang 检查 ABI 0x00020000、fault record 布局/函数签名；实际 ELF 要求历史 64 公共符号（54 base + 10 extension，允许上游新增 public API、拒绝内部恢复 symbols 泄漏）、下载后复验，不允许降级或空壳实现。Manifest hostRecovery 的 `targetRuntimeVerified` 始终 false，直至独立设备验收。

### OHCodec EOF drain 与 P7 观察候选

旧 exact ohdec SHA `a119940d...` 可能在平台 EOS 后等输出100ms超时又取输入并提交空普通包。新独立 `eos-drain-edits.json` 先校验旧完整源，再维护真实 EOF / 成功 EOS 边界：EOF input 等待仍检查输出，EOS 后仅 output-only drain，无 EAGAIN 假进度与非法普通提交；5s 跨调用累计 monotonic active wait budget（不含暂停间隔），平台错误/代际改变立即返回，flush 重置。旧/新实际函数平台-double CI 覆盖 >100ms 回调、积压 input、多帧及 EOS、timeout/fault、flush fresh epoch。另锁定 B renderer pair/actual shader-dispatch 到 swapchain observation，仅用于真机证据，不代表 FEL 正确合成已验。

### P7 cooperative decoder progress (experimental)

`ohcodec_async_receive=1` is an explicit opt-in by the paired mpv scheduler, default false. The read-only `ohcodec_retry_pending` option distinguishes waiting on hardware input/output from FFmpeg demux input EAGAIN. A cooperative receive waits at most 2 ms per hardware callback slice, then yields so the scheduler can release downstream-held native tokens; the total active EOF wait budget remains five seconds and native output EOS remains the only successful EOF. A normal input wait can also wake on output callback. Generation retirement, Surface quarantine, existing one-shot output tokens and source/ABI gates remain unchanged. Periodic/per-flush aggregated wait counts and actual monotonic wait time are diagnostic only. Exact source tests reproduce same-thread backpressure and ignored-output prior failures; platform double and compiled marker evidence do not establish target FPS or successful playback. Deploy only the combined candidate with both v1 options and the paired mpv scheduler—not the six-library SDK alone as a replacement for an older consumer.

Opt-in ordinary hardware waits with a retained packet have a separate consecutive five-second active-wait budget, reset on real packet or frame progress; missing demux input or pause does not charge it. With 2 ms actual waits and a 5 ms scheduler retry, five active seconds may take roughly 17.5 s wall time (not a wall-clock guarantee; inactive graph time is excluded). Both errors remain explicit and the generation is latched until flush.

### Confirmed P7 BL/EL scope

The coordinated mpv opt-in is restricted to a confirmed P7 dependent BL/EL stream pair, not all OHCodec sessions. P5, P8, SDR and absent/ambiguous or conflicting P7 pair evidence keep default normal OHCodec receive; no FFmpeg behavior or ABI change. The default still wakes input waits on output callbacks, rejects post-EOS inputs, and preserves bounded synchronous EOF and generation cancellation. Both enabled/disabled mpv log markers must exist in the actual target binary; static strings are not runtime proof. MateTV P7 previously completed 240/240; P5-60 showed ~42–44 acquired frames/s and high ordinary hardware retries (not proven decoder-drop stage). Revalidate same-sample P5 cadence, single-layer natural EOF, and unchanged P7 completion on specifically authorized device acceptance.

### Terminal-only cooperative receive and opt-in performance observations

MateTV single-layer P8.1 independently authored 10.01s test showed a real synchronous native EOF timeout even without EL: 240 Surface PTS accounted but final frame arrived after timeout; no clean video EOF. Keep ordinary single-layer feed unchanged and negotiate separate private bool `ohcodec_async_eof=1` with the paired mpv scheduler, default false, only after actual FFmpeg input EOF. The confirmed P7 all-through bool `ohcodec_async_receive` remains unchanged. Both cooperative modes retain the five-second accumulated active wait budget, EOS-once and generation cancellation. An old caller with no handshake remains synchronous; do not claim target EOF acceptance merely from host doubles.

The private bool `ohcodec_perf_observation` is disabled by default and explicitly selected only for a diagnostic session. It does not change decode, clocks, frame dropping, buffer pools or GPU quality. `OHCodec perf v1` aggregate snapshots every128 A-prepared frames and after the gate drains on flush/close: admitted input/output callbacks vs successful enqueue/highwater, fetched packets vs accepted complete AUs/fragments/bytes, parse and native API accumulated/max monotonic timings, non-EOS native outputs vs A-prepared frames/discard flags, relative PTS span and duplicate/backward counts, admitted one-shot render/free results and existing wait totals. Checkpoints are asynchronous relaxed-count snapshots, final snapshots are gate-drained. A prepared frame is not guaranteed to reach mpv (generic FFmpeg may discard a flagged frame); compare B's actual avcodec_receive_frame return, VO drop/submit and GPU counters. Release counts are the opaque Surface token native render/free path, not the direct EOS/software release path. No new per-frame log or user identifiers. A/B/C must remain exact same candidate and use explicit diagnostic opt-in only for separately authorized real-device acceptance.

### V2 opt-in renderer stage attribution

The B source pin adds two candidate-only patches for detailed mpv/libplacebo aggregate stage instrumentation. No FFmpeg source or decoder policy changes. The explicit diagnostic flag remains false by default; no per-frame log, renderer-quality changes, buffer changes or public ABI extension. Actual P5 60fps diagnostic V1 showed native OHCodec output/A-prepared and raw/wrapper-delivered rates around60/s, while the VO pre-draw drop stage accounted for the approximately43/s GPU valid submits. V2 differentiates actual CPU draw/flip segments, Vulkan acquire/fence/swap behavior, shader/cache/readback, and independently sampled GPU timings; these are measurements, not a declared performance fix. Both target-before-package and download-after-package ELF audits reject any private `pl_vidall_perf_*` dynamic symbol, and require the four new compiled V2 markers in addition to all previous source/ABI gates. Runtime and real-device acceptance remain separate.


## 独立 P7 MEL 未使用的软件 EL 上传候选（仅本草稿分支）

This candidate leaves FFmpeg, recovery, base-layer hardware decode, EL software decode, pairing, RPU/NLQ metadata, FEL, renderer quality and existing V2 diagnostics unchanged. The thirteenth ordered source patch skips only an attached known software EL when the effective base representation is Dolby Vision with non-null metadata and explicitly inactive NLQ. The source mp_image retains EL ownership; only unused libplacebo frame preparation/texture upload is omitted. Unknown metadata, unknown/hardware EL and active FEL retain their existing mapping paths.

Measured device evidence before this patch: Pad P8/MEL/FEL decoded/pair-delivered all 240 frames but VO pre-draw drops were 5/116/146; queue_update wall time 0.058/45.926/39.702 ms per draw. This candidate is a narrowly scoped optimization, not a claim of recovered Pad performance or physical DV output.

- B immutable source: `5a6f25ddf1b2c014874abdb12a0d69a29c88b2fc`; actual stacked source guard host preflight [52261235174](https://github.com/yaoshining/VidAll_Player/actions/runs/52261235174), test-only head 361080cf9ac87b7c18f5a1e8f0ccb3961cd6fb25 uses identical source patch 8791d1e705879bd59d0808731238fe324c132954.
- A independent real offscreen semantic preflight [52261086758/job161614820586](https://github.com/yaoshining/ohos_ijkplayer/actions/runs/52261086758/job/161614820586), source commit 48e3557b699d386d8769ef2c0f0eaa484846bb1a, same locked libplacebo 7.387.0 and three exact source patches. Actual Vulkan llvmpipe software device, synthetic 10-bit DV representation, attached/omitted MEL all 16,384 float channel values bit-identical, peak 0.530794144/average 0.469682753 equal, reshape 2/2, EL acquire/release 0 and NLQ 0. Active FEL nonzero residual positive control: 12,227 channel values changed, max absolute difference 0.141521394, reshape/NLQ/acquire/release 2 each. Real offscreen readback, no media parser or hardware/device performance claim.
- Existing V2 SDK artifact 18024098349 remains immutable. This independent candidate must independently compile all eight libraries and pass the existing ABI/ELF/checksum/source/download gates. No formal release, signing, installation or target-runtime evidence.


## 独立 P7 FEL 软件 EL 上传观测 V3（基于 MEL #17）

This separate candidate adds only the fourteenth ordered source patch to the immutable MEL #17 input. No hardware-output observation patch, new decode, FEL policy, quality change, buffer pool or synchronization behavior change. Existing `vidall-perf-observation` remains explicit opt-in, default false. V3 counts candidate software enhancement-layer upload frame/plane counts, bytes, direct-vs-copy backing paths, actual CPU elapsed upload/existing wait/texture destruction calls; GPU upload completion remains explicitly unavailable. Do not infer GPU completion, physical display or FPS improvement. The aggregate uses VO lifetime scope and includes final queue release, not raw per-frame logs. The actual combined binary must include V3 stage and scope markers, no private new diagnostic dynamic symbols, and all historical ABI/ELF/manifest gates remain mandatory.

- B exact source `030d982abe90560a47136de59f1d30a479f66674` patch c07c93f98e5dfa59e2938c593fc1320f431992b8. Actual source [52266892822](https://github.com/yaoshining/VidAll_Player/actions/runs/52266892822), producer [52266892788](https://github.com/yaoshining/VidAll_Player/actions/runs/52266892788), diagnostic host [52266892709](https://github.com/yaoshining/VidAll_Player/actions/runs/52266892709) green. Previous thirteen patches independently confirmed same Git blobs and bytes.
- Existing MEL-only SDK artifact 18038275055 and V2 18024098349 remain immutable. Device acceptance separately authorized; no install, merge or formal release.


## 独立 FEL 有界软件 EL 纹理复用候选（基于 V3 #19）

The fifteenth ordered source patch adds only an idle, VO-thread-owned software EL texture cache. Eight idle texture handles and 16 MiB format-based storage-estimate ceiling; only known residual-bearing DV software EL host-pointer uploads on OHOS Vulkan are eligible. Exact image-format/plane/dimensions/texture-format match, full existing upload and host pointer callbacks remain unchanged. Recycle only after final libplacebo frame-queue unmap, move ownership and invalidate contents, never alias simultaneously mapped frames, do not cache partial or direct-buffer uploads. Reset/seek/reconfig/drain/VO-destroy retire pool epochs and clear idle entries; same session and load binding excludes stale source frames. No new GPU waits, flushes, renderer quality changes, downscaling, EL omission, decode/scheduler changes, or physical output claims. The cap estimates formatted storage, not driver heap. V3 adds actual idle pool count/estimated bytes and retains upload/reuse counters; GPU upload completion remains explicitly unavailable.

Measured Pad V3 baseline: MEL 237/240 after prior omission optimization; FEL 98/240 despite 240/240 decoded pairs and requested NLQ, 132 EL frame uploads /396 new plane textures, no reuse/direct buffers; CPU upload API wall 3.388 s. This motivated this candidate but does not establish a target speedup.

- B exact source `93312bb4fa23c572faefa72eec9e4e6f8c4776cc` / patch dee657b75ba4b27d836b8c91bf90f32e0c5b2813. Actual source preflight [52281022496/job161681077516](https://github.com/yaoshining/VidAll_Player/actions/runs/52281022496/job/161681077516) green, prior fourteen source patch blobs identical. 8-handle/16MiB bounds, exact owner/epoch/format guards and defensive duplicate handling verified.
- A independent exact real offscreen semantic preflight [52279970118/job161677567820](https://github.com/yaoshining/ohos_ijkplayer/actions/runs/52279970118/job/161677567820), commit dbb1788b7e024147db3c01ab750007bd89f275ac. Real LP7.387 and three exact existing patches; Vulkan llvmpipe, 16 varying nonzero residual 3-plane EL inputs, actual pl_queue overlapping mixes, reset/purge and dimension changes; fresh versus independent bounded idle pool all 262,144 float channel values bit-identical, NLQ16/16, all 48 host callbacks observed, new textures 48→30 / reused18 despite 18 incompatible dimension transitions, no explicit wait until final readback. Stale no-reupload red mutant changed 38,952 channels, maxdiff 0.432193279. Prior MEL exact 16,384 channels/peak metadata and positive FEL control repeated. This proves LP reuse semantic pattern on software Vulkan, not actual target throughput or target-device equivalence.
- Candidate actual ARM64 target build and independent downloaded file/ABI verification must retain all previous ABI and private diagnostic dynamic-symbol gates plus compiled V3 pool markers. Existing V2, MEL, V3 and hardware-output candidates remain unchanged; no target runtime, device installation, merge or formal release.


## 独立 FEL 无损 CbCr 交错上传候选（基于纹理复用 #20）

The sixteenth ordered patch adds a narrowly guarded software EL Cb/Cr packing path. Exact native-endian YUV420P10/limited range/16-bit lanes with color_depth10 and bit_shift0, positive host rows, same half-size EL geometry, left/center chroma siting, exact R16/RG16 selected formats/component mappings/caps, equal float intermediate precision and exact Lanczos/Hermite effective filters, same-frame peak enabled, no frame mixer/custom hooks/LUT/antiring, OHOS Vulkan only. Luma upload remains ordinary. Packs all native U/V bytes losslessly without resampling, bit shifting or changing RPU/NLQ; only complete packed upload replaces two original chroma descriptors with one. Two bounded 4 MiB scratch leases per VO with atomic callback ownership; busy/unsupported/allocation falls back to unchanged planar path, failed packed upload quarantines scratch and retries untouched planar U/V only if actual GPU not failed; scratch freed after existing GPU context destruction, unsafe retained GPU untouched. Texture pool format keys separate R16/RG16. No new waits, no delayed peak, no quality/filter changes, no EL or RPU omissions.

Pad #428 pool candidate measured FEL 179/240 output vs98/240 V3, full EL decode/pair240, new3/reuse534/destroy3 plane textures, upload CPU wall2.264ms/frame vs25.67ms, remaining render51.953ms/draw / current peak readback42.913ms/draw / fresh fused reshape/FEL23.645ms nested. Actual peak path is one per source render, blocking readback required for same-frame data; post-render metadata getter total0.383ms for 179 and does not duplicate GPU readback. This candidate addresses one duplicated chroma separable sampler, not the current peak dependency.

- B immutable source `d0429f2ba0e4972182026425c43d424d684c6c73` / patch 87ac2704cc2a4ed30c25aeab1ca5dad1e2d79aea. Actual hosted [source gate 52301182606/job161748188922](https://github.com/yaoshining/VidAll_Player/actions/runs/52301182606/job/161748188922), [producer 52301182633](https://github.com/yaoshining/VidAll_Player/actions/runs/52301182633), [diagnostic 52301182680](https://github.com/yaoshining/VidAll_Player/actions/runs/52301182680), all green. Previous fifteen source patch blobs identical.
- A independent real exact-helper semantic [52301676037/job161749849930](https://github.com/yaoshining/ohos_ijkplayer/actions/runs/52301676037/job/161749849930), scratch commit 40a3b4c3cd68276909abf840085d26fba726a570. Exact B new header Git blob 4ddea532a820419bcec6da114c1335fd673be97c extracted from pinned patch and compiled into actual LP Vulkan llvmpipe test; 5 limited-range 10-bit scenarios / 224,256 rendered float channels bit-identical planar vs packed, current peak/scene bit exact, positive actual NLQ residual versus omitted. Lanczos actual success dispatches15→12 over3 frames, scaling steps18→12, plane upload calls9→6 at equal logical bytes; main Hermite downscale 64→48 dispatches21→18 with 27,648 channels bit exact. Bilinear no dispatch reduction. Actual 960x540 CbCr native-lane helper host p50 .172ms/p95 .193ms, 4,147,200 bytes memory traffic per frame, not Pad timing. Earlier real MEL equality and FEL positive control passed. No claim of target equivalence or FPS gain.
- Target candidate must pass existing eight-library ELF/ABI/source/download gates, including V3 packed counters and private diagnostic symbol denial. Existing V2/MEL/V3/pool/HW candidates remain immutable; no HW output/track integration and no device installation, signing, merge or formal release.
