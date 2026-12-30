/* Actual FFmpeg 9 URLContext / AVIO scope regression, no mocked transport. */
#include <stdio.h>
#include <string.h>
#include <libavformat/avformat.h>
#include "libavformat/url.h"
#include "libavformat/http.h"
#include <libavutil/opt.h>

int main(int argc, char **argv)
{
    AVIOContext *io = NULL;
    URLContext *url = NULL;
    AVDictionary *opts = NULL, *change = NULL;
    const AVClass *https = avio_protocol_get_class("https");
    unsigned char payload[2];
    int ret, result = 1;
    if (argc != 10 || !https ||
        !av_opt_find(&https, "vidall_https_ignore_origin", NULL, 0, AV_OPT_SEARCH_FAKE_OBJ))
        return 2;
    avformat_network_init();
    if (strcmp(argv[2], "-")) av_dict_set(&opts, "vidall_https_ignore_origin", argv[2], 0);
    if (strcmp(argv[3], "-")) av_dict_set(&opts, "tls_verify", argv[3], 0);
    if (strcmp(argv[4], "-")) av_dict_set(&opts, "vidall_peer_cert_sha256", argv[4], 0);
    if (strcmp(argv[5], "-")) av_dict_set(&opts, "http_proxy", argv[5], 0);
    av_dict_set(&opts, "max_redirects", argv[6], 0);
    av_dict_set(&opts, "protocol_whitelist", argv[7], 0);
    av_dict_set(&opts, "rw_timeout", "2000000", 0);
    if (!strcmp(argv[8], "reuse") || !strcmp(argv[8], "change") || !strcmp(argv[8], "late")) {
        ret = ffurl_open_whitelist(&url, argv[1], AVIO_FLAG_READ, NULL, &opts, argv[7], NULL, NULL);
        if (ret < 0) goto done;
        if (!strcmp(argv[8], "change"))
            av_dict_set(&change, "http_proxy", "http://127.0.0.1:1", 0);
        if (!strcmp(argv[8], "late"))
            av_dict_set(&change, "vidall_https_ignore_origin", argv[9], 0);
        ret = ff_http_do_new_request2(url, !strcmp(argv[8], "late") ? argv[1] : argv[9], &change);
        result = ret < 0 ? 0 : 3;
        goto done;
    }
    ret = avio_open2(&io, argv[1], AVIO_FLAG_READ, NULL, &opts);
    if (ret < 0) goto done;
    if (av_dict_get(opts, "vidall_https_ignore_origin", NULL, 0)) { result = 3; goto done; }
    if (avio_read(io, payload, 2) != 2 || memcmp(payload, "OK", 2)) { result = 3; goto done; }
    if (!strcmp(argv[8], "seek")) io->direct = 1;
    if (!strcmp(argv[8], "seek") &&
        (avio_seek(io, 1048576, SEEK_SET) != 1048576 ||
         avio_read(io, payload, 2) != 2 || memcmp(payload, "OK", 2))) { result = 3; goto done; }
    result = 0;
done:
    avio_closep(&io);
    ffurl_closep(&url);
    av_dict_free(&opts);
    av_dict_free(&change);
    avformat_network_deinit();
    return result;
}
