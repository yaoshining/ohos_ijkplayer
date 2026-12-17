# ARM64 Phase30 无 Samba 核心交接

适用于已用 `mpv_stream_cb_add_ro` + 私有 `libsmb2` 接管 SMB 的 VidAll_Player（基线 `6613080a8449a4bc61e4c345b96a455dd5e914ce`）。此配置不注册 FFmpeg 的 `libsmbclient` 协议，不用于仍直接依赖 FFmpeg 处理 `smb://` 的消费者。历史构建及 Issue #12 x86_64 SDK 继续默认包含 SMB，未迁移到此配置。

`ohcodec_smb_runtime_configure_v1@@LIBAVFORMAT_62` 继续导出，因为现有 Player 进程启动会直接调用它。无 SMB 配置下它只检查参数结构大小，不读写目录；有效参数返回成功，错误参数仍返回 `-1` 并设置 `EINVAL`。软件解码、OHCodec、HTTP/HTTPS/TLS、HLS、常见容器和其余配置沿用 Phase30 恢复版。静态 TLS 单独构建，包含 GnuTLS 及其构建依赖，不下载或构建 Samba、popt、Heimdal/Kerberos、talloc、tevent 或 NDR。

## 独立构建

从干净的生产者 checkout 执行。`FFMPEG_GIT` 是包含上游 FFmpeg 提交 `140fd653aed8cad774f991ba083e2d01e86420c7` 的本地 Git 仓；工作树改动不会被读取。`BASELINE` 是 Player 上述提交的 `release/inputs/004-normal-core`（含实际二进制，不是 LFS 指针）。兼容性由本机 ARM64 目标交叉构建与 ELF 检查确认，不借用历史真机记录或 CI 结果。

```sh
set -eu
R=tools/ffmpeg8/phase30-close-recovery
NDK=/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/native
mkdir -p out
OUT=$(mktemp -d "$PWD/out/arm64-no-smb.XXXXXX")
python3 -B "$R/restore-phase30-source.py" --ffmpeg-git "$FFMPEG_GIT" --output "$OUT/source"
OHOS_NDK="$NDK" OHOS_ARCH=arm64-v8a WORK_DIR="$OUT/tls-work" PREFIX="$OUT/tls" \
  SOURCE_CACHE="$OUT/downloads" JOBS=8 bash tools/ffmpeg8/build-libsmbclient.sh --tls-only
python3 -B "$R/build.py" --no-smb --ndk "$NDK" --source "$OUT/source" \
  --dependencies "$OUT/tls" --output "$OUT/build"
python3 -B "$R/package-no-smb-core.py" --ndk "$NDK" --sdk "$OUT/build/sdk" \
  --baseline "$BASELINE" --output "$OUT/004-normal-core"
(cd "$OUT/004-normal-core" && shasum -a 256 -c SHA256SUMS)
```

`build/sdk` 是六库与开发头的生产者 SDK；`004-normal-core` 是八库接入候选，两套证据都可独立校验。`libmpv.so` 与 `libc++_shared.so` 逐字节沿用基线。兼容门禁检查所有导出（含版本）、所有套内 FFmpeg 版本化导入、AArch64 ELF 与 SONAME。字符串审计仅例外已追到来源的精确字面量：`libavformat` 的 `Samba` 是 ID3 曲风 #114，`KRB5PrincipalName` 等是 GnuTLS 自带 X.509 SAN/ASN.1 解析，不涉及 `libkrb5`；`libmpv` 的 `talloc_ctx` 属其自身 ta 实现。所有例外逐项写入报告，不例外任何 ELF 符号。

## Player 接入

- 整套替换 `release/inputs/004-normal-core/`，锁定 `manifest.json` 和各 `.so`；同步 `scripts/test/cloud-build/producer-input-lock.json` 与 `scripts/audit/normal-core-verify.py`，接受新的来源和许可证索引、`resources: []`，并以新的 ABI/依赖证据取代旧的 Samba 字符表与 `smb.conf` 门禁。不要改写或沿用旧版 `ffmpeg-recovery-merge.json` 声称新版来自历史合并；以新版 `source-lock.json` 与实际提交/SDK 摘要绑定。
- 当前 Player 的 `packages/vidall-player/src/main/ets/public/runtime.ets` 会读取 `vidall-runtime/smb.conf`，`native/runtime/process_runtime.cpp` 随后复制它；接入时删除旧 Samba 专用启动预检，或过渡期由 Player 独立保留原打包资源，避免 `RUNTIME_RESOURCE_FAILED`。保留 `libvidall_player_smb2.so` 与公开媒体源契约，不覆盖 VidAll 独立的 SMB 代理库。
- 按 Player 规范在 iMac CI 重打 HAR，VidAll 再换 HAR 重建 HAP。生产者交接包 `formalArtifactAllowed=false`，不能当作 Player 正式 HAR；需在使用新版核心的设备包中复验 SMB 回调、HTTPS/WebDAV、HLS、原位 seek 和 OHCodec 硬解。
- `no-smb-probe.c` 是可选的目标 CLI 冒烟：链接新版 `libavformat`、`libavutil`、`libavcodec` 和 `libavfilter`，使用八库目录作为加载路径，运行 `probe URL FORMAT CA_FILE`；`untrusted` 仅接受 HTTPS，且只有固定 GnuTLS 后端明确报告对端证书验证失败才算通过；DNS、连接或媒体打开失败不算通过。请用同一受控端点和受信 CA 另跑成功用例。`-` 代表不传额外 CA。`probe --inventory` 比较新旧库实际注册的协议、封装/解封装、编解码器和滤镜。探针还检查 `RTLD_NOW` 装载及读取视频包，不替代应用真机播放验证。
