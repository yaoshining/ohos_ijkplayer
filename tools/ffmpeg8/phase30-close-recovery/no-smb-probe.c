/* Target-side smoke: run with the candidate core in the loader search path. */
#include <dlfcn.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include <libavcodec/avcodec.h>
#include <libavfilter/avfilter.h>
#include <libavformat/avformat.h>
#include <libavformat/ohcodec_smb_runtime.h>
#include <libavutil/error.h>
#include <libavutil/log.h>

static int peer_certificate_rejected;

static void capture_tls_verification(void *context, int level, const char *format, va_list args)
{
    /* This exact diagnostic comes from the pinned GnuTLS peer-status check.
     * A transport error or a missing/invalid media file cannot set the flag. */
    if (level == AV_LOG_ERROR && !strcmp(format, "Peer certificate failed verification\n"))
        peer_certificate_rejected = 1;
    av_log_default_callback(context, level, format, args);
}

static int protocol(const char *expected)
{
    void *it = NULL;
    const char *name;
    while ((name = avio_enum_protocols(&it, 0)))
        if (!strcmp(name, expected))
            return 1;
    return 0;
}

static int inventory(void)
{
    void *it = NULL;
    const char *name;
    const AVInputFormat *demuxer;
    const AVOutputFormat *muxer;
    const AVCodec *codec;
    const AVFilter *filter;
    for (int output = 0; output <= 1; output++) {
        it = NULL;
        while ((name = avio_enum_protocols(&it, output)))
            printf("protocol-%d %s\n", output, name);
    }
    it = NULL;
    while ((demuxer = av_demuxer_iterate(&it)))
        printf("demuxer %s\n", demuxer->name);
    it = NULL;
    while ((muxer = av_muxer_iterate(&it)))
        printf("muxer %s\n", muxer->name);
    it = NULL;
    while ((codec = av_codec_iterate(&it)))
        printf("%s %s\n", av_codec_is_decoder(codec) ? "decoder" : "encoder", codec->name);
    it = NULL;
    while ((filter = av_filter_iterate(&it)))
        printf("filter %s\n", filter->name);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--inventory"))
        return inventory();
    if (argc != 4 || !protocol("http") || !protocol("https") || !protocol("tls") || protocol("libsmbclient"))
        return 1;
    struct ohcodec_smb_runtime_v1 legacy = { .struct_size = sizeof(legacy) };
    if (ohcodec_smb_runtime_configure_v1(NULL) != -1 || errno != EINVAL ||
        ohcodec_smb_runtime_configure_v1(&legacy))
        return 2;
    void *mpv = dlopen("libmpv.so", RTLD_NOW | RTLD_LOCAL);
    if (!mpv) {
        fprintf(stderr, "libmpv RTLD_NOW: %s\n", dlerror());
        return 3;
    }
    if (!dlsym(mpv, "mpv_create") || !dlsym(mpv, "mpv_stream_cb_add_ro"))
        return 4;
    avformat_network_init();
    const int negative = !strcmp(argv[2], "untrusted");
    if (negative && strncmp(argv[1], "https://", sizeof("https://") - 1))
        return 5;
    AVDictionary *opts = NULL;
    av_dict_set(&opts, "rw_timeout", "5000000", 0);
    av_dict_set(&opts, "tls_verify", "1", 0);
    if (strcmp(argv[3], "-"))
        av_dict_set(&opts, "ca_file", argv[3], 0);
    if (negative) {
        AVIOContext *io = NULL;
        av_log_set_callback(capture_tls_verification);
        int ret = avio_open2(&io, argv[1], AVIO_FLAG_READ, NULL, &opts);
        av_log_set_callback(av_log_default_callback);
        avio_closep(&io);
        av_dict_free(&opts);
        printf("untrusted TLS result=%d peer_certificate_rejected=%d\n", ret, peer_certificate_rejected);
        return ret < 0 && peer_certificate_rejected ? 0 : 5;
    }
    AVFormatContext *input = NULL;
    int ret = avformat_open_input(&input, argv[1], NULL, &opts);
    av_dict_free(&opts);
    if (ret < 0 || (ret = avformat_find_stream_info(input, NULL)) < 0) {
        fprintf(stderr, "open/stream info: %s\n", av_err2str(ret));
        avformat_close_input(&input);
        return 6;
    }
    int video = av_find_best_stream(input, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0);
    AVPacket *packet = av_packet_alloc();
    int found = 0;
    for (int i = 0; video >= 0 && packet && i < 100 && av_read_frame(input, packet) >= 0; i++) {
        found = packet->stream_index == video;
        av_packet_unref(packet);
        if (found)
            break;
    }
    printf("RTLD_NOW=ok protocols=http,https,tls format=%s video=%d packet=%d\n",
           input->iformat->name, video, found);
    int ok = found && strstr(input->iformat->name, argv[2]);
    av_packet_free(&packet);
    avformat_close_input(&input);
    return ok ? 0 : 7;
}
