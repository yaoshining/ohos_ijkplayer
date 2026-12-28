/* Actual libavformat AVIO entry point; no mocked TLS or certificate parser. */
#include <stdio.h>
#include <string.h>
#include <libavformat/avformat.h>
#include <libavutil/dict.h>
#include <libavutil/error.h>
#include <libavutil/opt.h>

int main(int argc, char **argv)
{
    AVIOContext *io = NULL;
    AVDictionary *opts = NULL;
    const AVClass *tls_class = avio_protocol_get_class("tls");
    unsigned char payload[2];
    char error[AV_ERROR_MAX_STRING_SIZE];
    int ret;

    if (argc != 7 || !tls_class ||
        !av_opt_find(&tls_class, "vidall_peer_cert_sha256", NULL, 0, AV_OPT_SEARCH_FAKE_OBJ)) {
        fprintf(stderr, "missing actual GnuTLS pin AVOption or invalid arguments\n");
        return 2;
    }
    avformat_network_init();
    if (strcmp(argv[2], "-"))
        av_dict_set(&opts, "ca_file", argv[2], 0);
    av_dict_set(&opts, "tls_verify", argv[3], 0);
    if (strcmp(argv[4], "-"))
        av_dict_set(&opts, "verifyhost", argv[4], 0);
    if (strcmp(argv[5], "-"))
        av_dict_set(&opts, "vidall_peer_cert_sha256", argv[5], 0);
    if (strcmp(argv[6], "-"))
        av_dict_set(&opts, "external_sock", argv[6], 0);
    av_dict_set(&opts, "rw_timeout", "2000000", 0);
    ret = avio_open2(&io, argv[1], AVIO_FLAG_READ, NULL, &opts);
    if (ret < 0) {
        av_strerror(ret, error, sizeof(error));
        fprintf(stderr, "actual AVIO rejected: %s\n", error);
        av_dict_free(&opts);
        avformat_network_deinit();
        return 1;
    }
    if (!strncmp(argv[1], "tls://", 6)) {
        avio_closep(&io);
        av_dict_free(&opts);
        avformat_network_deinit();
        puts("actual direct TLS open succeeded");
        return 0;
    }
    ret = avio_read(io, payload, sizeof(payload));
    avio_closep(&io);
    av_dict_free(&opts);
    avformat_network_deinit();
    if (ret != sizeof(payload) || memcmp(payload, "OK", 2)) {
        fprintf(stderr, "unexpected application payload\n");
        return 3;
    }
    puts("actual AVIO received expected payload");
    return 0;
}
