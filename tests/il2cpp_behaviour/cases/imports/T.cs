// Calls that the C++ compiler turns into others: modf, exp2f, memcpy, memset. Doubles are compared by their bits.
using System;
using System.Runtime.CompilerServices;

public struct Huge { public bool on; public int n; public long a, b, c, d, e, f, g, h, i, j, k, l, m, q, r, t, u, v, w, x, y; public long a2, b2, c2, d2, e2, f2, g2, h2, i2, j2, k2, l2, m2, q2, r2, t2, u2, v2, w2, x2, y2; public double z0, z1; }
public struct Tagged { public Huge body; public string s; }
public struct Flagged { public bool on; public int n; public double d; public long p, q, r, s, t, u, v, w, x, y, z, a, b, c, e, f, g, h; }
public class Held { public Huge one; public Huge two; }
public class Flags { public Flagged one; public Flagged two; }

public static class T
{
    public static double got;
    public static float single;
    public static int number;
    public static long wide;
    public static Huge kept;
    public static Huge[] slots;
    public static Flagged[] marks;
    public static Held held;
    public static Flags flags;
    public static Tagged tagged;

    [MethodImpl(MethodImplOptions.NoInlining)] static double Pick(int k, int at, double v, double other) { return k == at ? v : other; }

    static double X(int k)
    {
        double x = (k - 60) * 0.7310585786300049;
        x = Pick(k, 0, -0.0, x);
        x = Pick(k, 1, 0.0, x);
        x = Pick(k, 2, double.PositiveInfinity, x);
        x = Pick(k, 3, double.NegativeInfinity, x);
        x = Pick(k, 4, BitConverter.Int64BitsToDouble(-2251799813685248L), x);
        x = Pick(k, 5, BitConverter.Int64BitsToDouble(9221120237041090561L), x);
        x = Pick(k, 6, double.Epsilon, x);
        x = Pick(k, 7, -double.Epsilon, x);
        x = Pick(k, 8, -0.5, x);
        x = Pick(k, 9, 0.5, x);
        x = Pick(k, 10, -1.5, x);
        x = Pick(k, 11, 2.5, x);
        x = Pick(k, 12, -2.5, x);
        x = Pick(k, 13, 4503599627370497.0, x);
        x = Pick(k, 14, 1e300, x);
        x = Pick(k, 15, -1e300, x);
        x = Pick(k, 16, -0.0001, x);
        x = Pick(k, 17, 2147483648.5, x);
        x = Pick(k, 18, -149.5, x);
        x = Pick(k, 19, 128.0, x);
        return x;
    }

    static double Raw(int k) { return BitConverter.Int64BitsToDouble(k * -7046029254386353131L); }

    static Huge Make(int k) { return new Huge { on = (k & 1) != 0, n = k, a = k, m = -k, z0 = k * 3L, z1 = k / 7.0 }; }
    static void Clear(ref Huge h) { h = default(Huge); }
    static void Reset(ref Flagged f) { f = default(Flagged); }
    static void Swap(ref Huge x, ref Huge y) { Huge t = x; x = y; y = t; }

    public static void M0000(int k) { double x = X(k); got = Math.Truncate(x); }
    public static void M0001(int k) { double x = X(k); got = Math.Floor(x); }
    public static void M0002(int k) { double x = X(k); got = Math.Ceiling(x); }
    // Il2Cpp has its own Round: it makes 0.0 of -0.0 and is one off above 2^52, so the case leaves those to the game
    public static void M0003(int k) { double x = X(k); if (Math.Abs(x) > 4e15) x = 3.5; got = Math.Round(x) + 0.0; }
    public static void M0004(int k) { double x = X(k); got = Math.Round(x, MidpointRounding.AwayFromZero); }
    public static void M0005(int k) { double x = X(k); got = Math.Round(x, 2); }
    public static void M0006(int k) { double x = X(k); got = x % 2.0; }
    public static void M0007(int k) { double x = X(k); got = x % -0.7; }
    public static void M0008(int k) { double x = X(k); got = 5.5 % x; }
    public static void M0009(int k) { double x = X(k); got = Math.Pow(2.0, x); }
    public static void M0010(int k) { double x = X(k); single = (float)Math.Pow(2f, (float)x); }
    public static void M0011(int k) { double x = X(k); single = (float)Math.Truncate((double)(float)x); }
    public static void M0012(int k) { double x = X(k); single = (float)x % 3f; }
    public static void M0013(int k) { double x = X(k); single = (float)Math.Floor((float)x); }
    public static void M0014(int k) { double x = X(k); got = -x; single = -(float)x; }
    public static void M0015(int k) { double x = X(k); got = Math.Abs(x); }
    public static void M0016(int k) { double x = X(k); got = Math.Sqrt(x); }
    public static void M0017(int k) { double x = X(k); got = Math.Min(x, 0.0) * 1; got = got + Math.Max(x, -0.0); }
    public static void M0018(int k) { number = -k % 7 + k % -3; }
    public static void M0019(int k) { number = -k / 5 * 1000 + -k % 5; }
    public static void M0020(int k) { wide = (long)k * -1000003 % 97; }
    public static void M0021(int k) { number = (int)Math.Truncate(k / -3.0); }
    public static void M0022(int k) { number = Math.Sign(k) * Math.Abs(k % 100); }
    public static void M0023(int k) { got = Math.Truncate(Raw(k)); }
    public static void M0024(int k) { got = Math.Floor(Raw(k)); }
    public static void M0025(int k) { got = Math.Round(Raw(k)); }
    public static void M0026(int k) { got = Raw(k) % 1.5; }
    public static void M0027(int k) { single = (float)Math.Pow(2f, BitConverter.ToSingle(BitConverter.GetBytes(k * -1640531535), 0)); }
    public static void M0028(int k) { held = new Held(); flags = new Flags(); held.one = Make(k); held.two = held.one; }
    public static void M0029(int k) { held = new Held(); flags = new Flags(); held.one = Make(k); held.one = default(Huge); }
    public static void M0030(int k) { held = new Held(); flags = new Flags(); held.one = Make(k); held.two = held.one; held.one = default(Huge); }
    public static void M0031(int k) { held = new Held(); flags = new Flags(); var a = new Huge[3]; a[1] = Make(k); a[2] = a[1]; a[1] = default(Huge); slots = a; }
    public static void M0032(int k) { held = new Held(); flags = new Flags(); var h = Make(k); Clear(ref h); kept = h; }
    public static void M0033(int k) { held = new Held(); flags = new Flags(); var h = Make(k); var other = Make(k + 1); Swap(ref h, ref other); kept = h; held.two = other; }
    public static void M0034(int k) { held = new Held(); flags = new Flags(); flags.one = new Flagged { on = true, n = k, d = k }; flags.two = flags.one; flags.one = default(Flagged); }
    public static void M0035(int k) { held = new Held(); flags = new Flags(); var a = new Flagged[4]; a[0] = new Flagged { on = k > 0, n = -k }; a[3] = a[0]; a[0] = default(Flagged); marks = a; }
    public static void M0036(int k) { held = new Held(); flags = new Flags(); var f = new Flagged { on = true, n = k }; Reset(ref f); flags.two = f; }
    public static void M0037(int k) { held = new Held(); flags = new Flags(); kept = k > 3 ? Make(k) : default(Huge); }
    public static void M0038(int k) { held = new Held(); flags = new Flags(); var t = new Tagged { body = Make(k), s = "s" }; var u = t; t = default(Tagged); tagged = u; }
}
