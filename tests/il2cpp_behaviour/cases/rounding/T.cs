// (Il2Cpp itself rounds -0.0 and the number below a half to other values than .NET does, so those two are not asked for.)
// Rounding, which the runtime does with the C library's modf, limits chosen without a jump, and doubles that go around loops.
using System;

public static class T
{
    public static double d, e;
    public static float f;
    public static int i;
    public static long l;

    static readonly double[] special = { 0.5, 1.5, 2.5, -0.5, -1.5, -2.5, BitConverter.Int64BitsToDouble(0x7ff8000000000000), double.PositiveInfinity, double.NegativeInfinity, 0,
        4503599627370497.5, -4503599627370495.5, 0.4999, -7, 1e300, 3.7, -3.7, 3.2, -3.2, 5e-324 };

    static double D(int k) { int n = (k & 0x7fffffff) % 23; return n < special.Length ? special[n] : k * 0.25; }

    public static void M0000(int k) { d = Math.Round(D(k)); }
    public static void M0001(int k) { d = Math.Round(D(k) / 4) * 4; }
    public static void M0002(int k) { double x = D(k); if (x < 2) x = 2; if (x > 9) x = 9; d = x; }
    public static void M0003(int k) { double x = D(k), a = 0.5, b = 100; x = x < a ? a : x > b ? b : x; d = Math.Round(x * 3) / 3; }
    public static void M0004(int k) { double x = D(k); int n = 0; while (x >= 10) { x /= 10; n++; if (n > 400) break; } x = Math.Round(x * 100) / 100; while (n > 0) { x *= 10; n--; } d = x; i = n; }
    public static void M0005(int k) { double x = D(k); int n = 1; if (x > 50) { do { x /= 7; n++; } while (x >= 7 && n < 500); } else if (x < -1) { do { x *= 0.5; n--; } while (x < -1 && n > -500); } d = Math.Round(x); i = n; }
    public static void M0006(int k) { f = (float)Math.Round((float)D(k)); }
    public static void M0007(int k) { i = (int)Math.Round(k * 0.5); l = (long)Math.Round(k * 0.7 + 0.1); }
    public static void M0008(int k) { d = Math.Truncate(D(k)); e = Math.Floor(D(k)) + Math.Ceiling(D(k + 1)); }
    public static void M0009(int k) { double s = 0; for (int n = 0; n < (k & 15); n++) { double x = D(k + n); s += Math.Round(x < -5 ? -5 : x > 5 ? 5 : x); } d = s; }
    public static void M0010(int k) { double x = D(k), y = D(k + 3); d = Math.Min(Math.Max(x, -2.5), 7.5); e = Math.Max(Math.Min(y, x), 1); }
    public static void M0011(int k) { double x = D(k); d = (k & 1) == 0 ? Math.Round(x) : Math.Floor(x + 0.5); }
    public static void M0012(int k) { f = MathF.Round((float)D(k)); i = (int)MathF.Round(k * 0.5f); }
    public static void M0013(int k) { d = Math.Round(D(k), 1); e = Math.Round(D(k), MidpointRounding.AwayFromZero); }
    public static void M0014(int k) { double x = D(k); x = x < 1 ? 1 : x; x = x > 90 ? 90 : x; x = x < 3 ? 3 : x; x = x > 70 ? 70 : x; x = x < 5 ? 5 : x; d = x; }

    // numbers without a sign: the compiler has no instruction for them
    static ulong[] big = { 0, 1, 1UL << 31, uint.MaxValue, 1UL << 52, (1UL << 53) + 1, 1UL << 63, (1UL << 63) + 1025, ulong.MaxValue, 0x8000008000000001, 12345678901234567890 };
    public static void M0901(int k) { ulong n = big[k % big.Length] + (ulong)k; d = n; e = (double)n * 0.5 - 1; }
    public static void M0902(int k) { ulong n = big[k % big.Length] ^ (ulong)k; f = (float)(double)n; d = f; }          // `(float)n` itself: Il2Cpp rounds to a double first, .NET does not
    public static void M0903(int k) { uint n = (uint)big[k % big.Length] - (uint)k; d = n; f = n; }
    public static void M0904(int k) { double sum = 0; foreach (var n in big) sum += (double)(n >> (k & 31)) / 3; d = sum; }
}
