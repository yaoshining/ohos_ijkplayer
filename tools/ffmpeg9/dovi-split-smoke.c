/* Exercise the real upstream bitstream filter, not a decoder or DV renderer.
 * Synthetic NALs test selection, EL header stripping, and packet timestamps.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libavcodec/avcodec.h>
#include <libavcodec/bsf.h>
#include <libavutil/opt.h>
#include <libavutil/version.h>

static const uint8_t bl[] = {0,0,0,1,0x02,0x01,0xaa,0x80};
static const uint8_t el[] = {0,0,0,1,0x02,0x01,0xbb,0x80};
static const uint8_t rpu[] = {0,0,0,1,0x7c,0x01,0xcc,0x80};
static const uint8_t input[] = {
    0,0,0,1,0x02,0x01,0xaa,0x80,
    0,0,0,1,0x7e,0x01,0x02,0x01,0xbb,0x80,
    0,0,0,1,0x7c,0x01,0xcc,0x80,
};

static void require(int condition, const char *message)
{
    if (!condition) {
        fprintf(stderr, "%s\n", message);
        exit(1);
    }
}

static void test(const char *mode, const uint8_t *main_nal, int keep_rpu)
{
    const AVBitStreamFilter *filter = av_bsf_get_by_name("dovi_split");
    require(filter != NULL, "dovi_split not registered");
    AVBSFContext *ctx = NULL;
    AVPacket *packet = av_packet_alloc();
    require(packet != NULL, "packet allocation failed");
    require(av_bsf_alloc(filter, &ctx) >= 0, "filter allocation failed");
    ctx->par_in->codec_type = AVMEDIA_TYPE_VIDEO;
    ctx->par_in->codec_id = AV_CODEC_ID_HEVC;
    ctx->par_in->width = 3840;
    ctx->par_in->height = 2160;
    ctx->time_base_in = (AVRational){1, 1000};
    require(av_opt_set(ctx->priv_data, "mode", mode, 0) >= 0, "invalid mode");
    require(av_bsf_init(ctx) >= 0, "filter initialization failed");
    require(av_new_packet(packet, sizeof(input)) >= 0, "packet data allocation failed");
    memcpy(packet->data, input, sizeof(input));
    packet->pts = 1000;
    packet->dts = 900;
    require(av_bsf_send_packet(ctx, packet) >= 0, "send failed");
    require(av_bsf_receive_packet(ctx, packet) >= 0, "receive failed");
    require(packet->size == (int)(sizeof(bl) + keep_rpu * sizeof(rpu)), "unexpected filtered size");
    require(memcmp(packet->data, main_nal, sizeof(bl)) == 0, "wrong BL or EL");
    if (keep_rpu)
        require(memcmp(packet->data + sizeof(bl), rpu, sizeof(rpu)) == 0, "RPU not preserved");
    require(packet->pts == 1000 && packet->dts == 900, "packet timing lost");
    printf("PASS %s\n", mode);
    av_packet_free(&packet);
    av_bsf_free(&ctx);
}

int main(void)
{
    require(avcodec_version() == AV_VERSION_INT(63,24,100), "not FFmpeg 9.1 ABI");
    test("bl", bl, 0);
    test("bl_rpu", bl, 1);
    test("el", el, 0);
    test("el_rpu", el, 1);
    return 0;
}
