// Math.Clamp put into its caller: the hidden method that raises the error for a minimum above the maximum cannot be named there.
using System;

public static class T
{
    public static double d;
    public static float f;
    public static int i;
    public static long l;
    public static string s;

    static int A(int k) => k % 7 - 3;
    static int B(int k) => k % 5;

    public static void M0000(int k) { i = Math.Clamp(k, A(k), B(k)); }
    public static void M0001(int k) { i = 5; try { i = Math.Clamp(k, B(k), A(k)); } catch (ArgumentException e) { s = e.Message + e.ParamName; } }
    public static void M0002(int k) { f = Math.Clamp(k * 0.3f, A(k) * 1.5f, B(k)); }
    public static void M0003(int k) { d = Math.Clamp(k * 0.3, A(k) * 1.5, B(k) * 0.7); }
    public static void M0004(int k) { l = Math.Clamp(k * 5000000000L, A(k) * 3000000000L, B(k) * 4000000000L); }
    public static void M0005(int k) { i = Math.Clamp((byte)k, (byte)A(k), (byte)B(k)); }
    public static void M0006(int k) { i = Math.Clamp((short)k, (short)A(k), (short)B(k)); }
    public static void M0007(int k) { l = (long)Math.Clamp((ulong)k, (ulong)B(k), (ulong)(k & 15)); }
    public static void M0008(int k) { i = (int)Math.Clamp((uint)k, (uint)B(k), (uint)A(k)); }
    public static void M0009(int k) { f = k; try { f = Math.Clamp(k * 1f, B(k), A(k)); } finally { i = k; } }
    // whether it is NaN, not which: Il2Cpp writes the literal with another sign than C# does
    public static void M0010(int k) { f = Math.Clamp(k % 3 == 0 ? float.NaN : k, k % 4 == 0 ? float.NaN : 1, k % 5 == 0 ? float.NaN : 9); i = float.IsNaN(f) ? 1 : 0; if (i == 1) f = 0; }
    public static void M0011(int k) { i = 0; for (int n = 0; n < 4; n++) i += Math.Clamp(n * k, 0, k); }
}
