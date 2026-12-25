// Constants the compiler keeps in tables and looks up by the answer of a comparison or by a few bits of a number, and jumps
// through a table without a check of the number, as a mask leaves no other values.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    public static float f;
    public static double d;
    public static int i;
    public static long l;
    public static string s;

    [MethodImpl(MethodImplOptions.NoInlining)] static float F(int k) { return k * 0.37f - 4f; }

    public static void M0000(int k) { f = F(k) > 1.5f ? 0.35f : 12.25f; }
    public static void M0001(int k) { d = F(k) < 0f ? -0.1 : 1e300; i = 3; }
    public static void M0002(int k) { f = F(k) * (F(k + 1) >= 2f ? 0.7f : -0.6f); }
    public static void M0003(int k) { f = float.IsNaN(k == 3 ? float.NaN : F(k)) ? 0.1f : 0.2f; f += k == 7 ? 100.5f : 33.25f; }
    public static float M0004(int k) { switch (k & 7) { case 0: return 1.5f; case 1: return -2.25f; case 2: return 0f; case 3: return 9.125f; case 4: return -0f; case 5: return 3e30f; case 6: return 0.1f; default: return 7f; } }
    public static int M0005(int k) { switch (k & 3) { case 0: return 77; case 1: return -5; case 2: return 100000; default: return 13; } }
    public static long M0006(int k) { switch ((uint)k % 5) { case 0: return 1L << 40; case 1: return -3; case 2: return 17; case 3: return 5000000000; default: return 0; } }
    public static void M0007(int k)
    {
        s = "";
        switch (k & 3) { case 0: s += "a" + k; break; case 1: s = null; break; case 2: s += F(k); goto case 0; default: i = k; s += "z"; break; }
        switch ((k >> 2) & 7) { case 1: s += "1"; break; case 2: l = k; break; case 3: s += l; break; case 5: s += "5"; l++; break; case 6: s += f; break; }
    }
    public static void M0008(int k) { int n = 0; for (int q = 0; q < 6; q++) switch ((k + q) & 3) { case 0: n += q; break; case 1: n *= 3; break; case 2: n ^= k; break; case 3: n -= 7; break; } i = n; }
    public static void M0009(int k) { bool a = F(k) > 0f, b = (k & 5) == 1; f = (a ? 1.25f : 2.5f) + (b ? 10.1f : 20.2f) + (a && b ? 0.001f : 0.002f); d = a ^ b ? 3.3 : 4.4; }
    public static void M0010(int k) { byte b = (byte)k; i = b > 100 ? 250 : 11; l = b == 3 ? 1L << 33 : 5; s = k > 4 ? "more" : "less"; }

    // strings picked by number: a table of the places they are kept in
    [MethodImpl(MethodImplOptions.NoInlining)]
    static string Name(int k) { switch (k) { case 0: return "zero"; case 1: return "one"; case 2: return "two"; case 3: return "three"; case 4: return "zero"; case 6: return "six"; default: return "many"; } }
    [MethodImpl(MethodImplOptions.NoInlining)]
    static string Short(int k) { return (k & 3) switch { 0 => "n", 1 => "e", 2 => "s", _ => "w" }; }
    [MethodImpl(MethodImplOptions.NoInlining)]
    static string Pick(int k) { return k > 3 ? "high" : "low"; }
    public static void M0020(int k) { s = Name(k); }
    public static void M0021(int k) { s = Short(k) + Short(k + 1); }
    public static void M0022(int k) { s = Pick(k) + (k % 2 == 0 ? "even" : "odd"); }
}
