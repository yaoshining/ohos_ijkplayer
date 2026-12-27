/* Exercise the real upstream bitstream filter, not a decoder or DV renderer.
 * Synthetic NALs test selection, EL header stripping, and packet timestamps.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libavcodec/avcodec.h>
#include <libavcodec/bsf.h>
#include <libavutil/mem.h>
#include <libavutil/opt.h>
#include <libavutil/version.h>

static const uint8_t bl[] = {0,0,0,1,0x02,0x01,0xaa,0x80};
static const uint8_t el[] = {0,0,0,1,0x02,0x01,0xbb,0x80};
static const uint8_t rpu[] = {0,0,0,1,0x7c,0x01,0xcc,0x80};
/* Use three-byte Annex-B start codes to avoid treating the extra zero
 * byte of a four-byte delimiter as trailing payload in the generic parser.
 * The length-prefixed path exercises the independent hvcC framing. */
static const uint8_t input[] = {
    0,0,1,0x02,0x01,0xaa,0x80,
    0,0,1,0x7e,0x01,0x02,0x01,0xbb,0x80,
    0,0,1,0x7c,0x01,0xcc,0x80,
};
static const uint8_t input_nalff[] = {
    0,0,0,4,0x02,0x01,0xaa,0x80,
    0,0,0,6,0x7e,0x01,0x02,0x01,0xbb,0x80,
    0,0,0,4,0x7c,0x01,0xcc,0x80,
};

static void require(int condition, const char *message)
{
    if (!condition) {
        fprintf(stderr, "%s\n", message);
        exit(1);
    }
}

static void test(const char *mode, const uint8_t *main_nal, int keep_rpu, int nalff)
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
    if (nalff) {
        ctx->par_in->extradata = av_mallocz(23 + AV_INPUT_BUFFER_PADDING_SIZE);
        require(ctx->par_in->extradata != NULL, "hvcC allocation failed");
        ctx->par_in->extradata_size = 23;
        ctx->par_in->extradata[0] = 1;
        ctx->par_in->extradata[21] = 3; /* lengthSizeMinusOne */
    }
    ctx->time_base_in = (AVRational){1, 1000};
    require(av_opt_set(ctx->priv_data, "mode", mode, 0) >= 0, "invalid mode");
    require(av_bsf_init(ctx) >= 0, "filter initialization failed");
    const int input_size = nalff ? sizeof(input_nalff) : sizeof(input);
    require(av_new_packet(packet, input_size) >= 0, "packet data allocation failed");
    memcpy(packet->data, nalff ? input_nalff : input, input_size);
    packet->pts = 1000;
    packet->dts = 900;
    require(av_bsf_send_packet(ctx, packet) >= 0, "send failed");
    require(av_bsf_receive_packet(ctx, packet) >= 0, "receive failed");
    if (packet->size != (int)(sizeof(bl) + keep_rpu * sizeof(rpu))) {
        fprintf(stderr, "%s %s: unexpected size %d; bytes:", nalff ? "hvcC" : "Annex-B", mode, packet->size);
        for (int i = 0; i < packet->size; i++) fprintf(stderr, " %02x", packet->data[i]);
        fprintf(stderr, "\n");
        exit(1);
    }
    uint8_t expected_main[sizeof(bl)], expected_rpu[sizeof(rpu)];
    memcpy(expected_main, main_nal, sizeof(expected_main));
    memcpy(expected_rpu, rpu, sizeof(expected_rpu));
    if (nalff) {
        expected_main[3] = sizeof(bl) - 4;
        expected_rpu[3] = sizeof(rpu) - 4;
    }
    require(memcmp(packet->data, expected_main, sizeof(expected_main)) == 0, "wrong BL or EL");
    if (keep_rpu)
        require(memcmp(packet->data + sizeof(bl), expected_rpu, sizeof(expected_rpu)) == 0, "RPU not preserved");
    require(ctx->par_out->width == (main_nal == el ? 1920 : 3840), "wrong layer dimensions");
    require(packet->pts == 1000 && packet->dts == 900, "packet timing lost");
    printf("PASS %s %s\n", nalff ? "hvcC" : "Annex-B", mode);
    av_packet_free(&packet);
    av_bsf_free(&ctx);
}

int main(void)
{
    require(avcodec_version() == AV_VERSION_INT(63,24,100), "not FFmpeg 9.1 ABI");
    for (int nalff = 0; nalff < 2; nalff++) {
        test("bl", bl, 0, nalff);
        test("bl_rpu", bl, 1, nalff);
        test("el", el, 0, nalff);
        test("el_rpu", el, 1, nalff);
    }
    return 0;
}
