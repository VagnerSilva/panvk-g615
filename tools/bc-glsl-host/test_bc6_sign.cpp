/* BC6H signedness (csf-v11/244): the per-texel decoder of panvk_bc_bc6.comp
 * (the path of images that keep their raw blocks, which includes every
 * mutable image decoded twice) run as UFLOAT and as SFLOAT on the same
 * blocks.
 *   1. each result is checked against Mesa's CPU BPTC decoder of its own
 *      signedness;
 *   2. texels whose UF and SF decodes differ are counted;
 *   3. a texel map from one decoded plane to the other is searched for:
 *      a texel value of one plane seen with two values of the other proves
 *      that no conversion of a single decoded shadow can serve both views.
 *      Planes: the half results (compute, RGBA16F) and the UF result as the
 *      fragment path's compact B10G11R11 (RNE model).
 * usage: test_bc6_sign [blocks] */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <vector>
#include "bc6tex.cpp"

uvec3 gl_GlobalInvocationID;
extern "C" void ref_bc6(const uint8_t *blk, int texel, int sgn, float rgb[3]);

static uint32_t rng = 1;
static uint32_t lcg() { rng = rng * 1664525u + 1013904223u; return rng >> 8; }

static float half_f(uint h)
{
   int e = (h >> 10) & 31, m = h & 1023;
   float v = e ? std::ldexp(1.0f + m / 1024.0f, e - 15) : std::ldexp(m / 1024.0f, -14);
   return (h & 0x8000) ? -v : v;
}
static uint rne(uint h, int s, uint maxf)
{
   uint r = (h + (1u << (s - 1)) - 1 + ((h >> s) & 1)) >> s;
   return r > maxf ? maxf : r;
}

/* 16 texels as 48-bit RGB halves */
static void decode(const uint8_t *blk, bool sgn, uint64_t out[16])
{
   uint32_t tex[32];
   bc6tex::registers = {};
   bc6tex::registers.src = host_addr(blk);
   bc6tex::registers.src_row_B = 16;
   bc6tex::registers.dst = host_addr(tex);
   bc6tex::registers.dst_row_B = 32;
   bc6tex::registers.width = 4;
   bc6tex::registers.height = 4;
   bc6tex::registers.depth = 1;
   bc6tex::registers.format = sgn ? 144 : 143;
   for (int p = 0; p < 16; p++) {
      gl_GlobalInvocationID = uvec3(p & 3, p >> 2, 0);
      bc6tex::is_signed = false;
      bc6tex::shader_main();
   }
   for (int p = 0; p < 16; p++)
      out[p] = tex[2 * p] | (uint64_t)(tex[2 * p + 1] & 0xffff) << 32;
}

static uint64_t to_b10g11r11(uint64_t h)
{
   return rne(h & 0xffff, 4, 0x7bf) | rne((h >> 16) & 0xffff, 4, 0x7bf) << 11 |
          (uint64_t)rne(h >> 32, 5, 0x3df) << 22;
}

struct conflict_map {
   const char *name;
   std::map<uint64_t, uint64_t> seen;
   long conflicts = 0;
   void add(uint64_t key, uint64_t val)
   {
      auto [it, fresh] = seen.emplace(key, val);
      if (!fresh && it->second != val && conflicts++ < 2)
         printf("  %s: key %012llx -> %012llx and %012llx\n", name,
                (unsigned long long)key, (unsigned long long)it->second,
                (unsigned long long)val);
   }
};

int main(int argc, char **argv)
{
   const int NB = argc > 1 ? atoi(argv[1]) : 40000;
   static const int modes[] = {0, 1, 2, 3, 6, 7, 10, 11, 14, 15, 18, 22, 26, 30, 19, 31};
   long ref_diff[2] = {0, 0}, texels = 0, sign_diff = 0, neg = 0;
   conflict_map uf_to_sf{"UF half -> SF"}, sf_to_uf{"SF half -> UF"},
      cuf_to_sf{"UF B10G11R11 -> SF"};

   for (int b = 0; b < NB; b++) {
      uint8_t blk[16];
      for (auto &x : blk)
         x = lcg() & 0xff;
      if (b % 2 == 0) {
         /* random blocks in a forced mode (all of them) */
         int m = modes[b / 2 % 16];
         blk[0] = (blk[0] & ~(m < 2 ? 3 : 31)) | m;
      } else {
         /* mode 3 (one region, 10-bit endpoints): G and B endpoints zero,
          * random R endpoints and indices, so that texels share G and B */
         blk[0] = (blk[0] & ~31) | 3;
         uint64_t lo;
         memcpy(&lo, blk, 8);
         /* clear bits 15..34 (gw, bw) and 45..64 (gx, bx) */
         lo &= ~(((1ull << 20) - 1) << 15);
         lo &= ~(((1ull << 19) - 1) << 45);
         memcpy(blk, &lo, 8);
         blk[8] &= ~1; /* bit 64 */
      }

      uint64_t u[16], s[16];
      decode(blk, false, u);
      decode(blk, true, s);
      for (int p = 0; p < 16; p++) {
         for (int sg = 0; sg < 2; sg++) {
            const uint64_t v = sg ? s[p] : u[p];
            float ref[3];
            ref_bc6(blk, p, sg, ref);
            for (int c = 0; c < 3; c++)
               if (half_f((v >> (16 * c)) & 0xffff) != ref[c])
                  ref_diff[sg]++;
         }
         texels++;
         sign_diff += u[p] != s[p];
         neg += (s[p] & 0x800080008000ull) != 0;
         uf_to_sf.add(u[p], s[p]);
         sf_to_uf.add(s[p], u[p]);
         cuf_to_sf.add(to_b10g11r11(u[p]), s[p]);
      }
   }

   printf("%ld texels: vs Mesa BPTC UF %ld / SF %ld channel diffs\n", texels,
          ref_diff[0], ref_diff[1]);
   printf("UF != SF: %ld texels (%.1f%%), SF texels with a negative channel: %ld\n",
          sign_diff, 100.0 * sign_diff / texels, neg);
   printf("texel-map conflicts: UF half->SF %ld, SF half->UF %ld, "
          "UF B10G11R11->SF %ld\n",
          uf_to_sf.conflicts, sf_to_uf.conflicts, cuf_to_sf.conflicts);

   const bool pass = !ref_diff[0] && !ref_diff[1] && sign_diff &&
                     uf_to_sf.conflicts && sf_to_uf.conflicts && cuf_to_sf.conflicts;
   printf(pass ? "PASS\n" : "FAIL\n");
   return !pass;
}
