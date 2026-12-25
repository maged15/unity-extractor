// Eight bytes that are two things: structs of two halves, copied through locals, and numbers put together from parts.
using System;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;

public struct II { public int a, b; public II(int a, int b) { this.a = a; this.b = b; } }
public struct IF { public int a; public float b; }
public struct FF { public float a, b; }
public struct One { public string s; }
public struct Real { public double d; }
[StructLayout(LayoutKind.Explicit)] public struct Both { [FieldOffset(0)] public int low; [FieldOffset(4)] public int high; [FieldOffset(0)] public long whole; [FieldOffset(0)] public double real; }
[StructLayout(LayoutKind.Explicit)] public struct Two { [FieldOffset(0)] public float low; [FieldOffset(4)] public float high; [FieldOffset(0)] public long whole; [FieldOffset(0)] public double real; }

public interface IBox { void Inc(int d); int Val(); }
public struct Wide8 : IBox { public long f; public string s; [MethodImpl(MethodImplOptions.NoInlining)] public void Inc(int d) { f += d; } [MethodImpl(MethodImplOptions.NoInlining)] public int Val() { return (int)f + (s == null ? 0 : s.Length); } }
public struct Small1 : IBox { public byte f; public string s; [MethodImpl(MethodImplOptions.NoInlining)] public void Inc(int d) { f = (byte)(f + d); } [MethodImpl(MethodImplOptions.NoInlining)] public int Val() { return f + (s == null ? 0 : s.Length); } }

public static class T
{
    public static II pair;
    public static IF mixed;
    public static FF floats;
    public static One one;
    public static Real real;
    public static long wide;
    public static double number;
    public static float single;
    public static string text;
    static string[] names = { "a", "b", "c" };

    static float Nan(int k) { return BitConverter.ToSingle(BitConverter.GetBytes(0x7fc00000 | (k & 0x3fffff) | (k & 1) << 31), 0); }
    static float F(int k) { return k % 3 == 0 ? -0.0f : k % 3 == 1 ? Nan(k) : k * 0.25f; }

    public static void M0000(int k) { II x = new II(k, -k), y = x; x.a++; pair = y; wide = x.a * 1000L + x.b; }
    public static void M0001(int k) { II x = new II(k, 1); for (int i = 0; i < (k & 7); i++) { II t = x; x.a = t.b; x.b = t.a + i; } pair = x; }
    public static void M0002(int k) { II x = new II(1, 2), y = new II(k, k + 1); II z = k > 5 ? x : y; if ((k & 1) == 0) z.b = -1; pair = z; }
    public static void M0003(int k) { II x = new II(k, 2); try { x.b = 100 / (k & 3); } catch (DivideByZeroException) { x.a = -5; } pair = x; }
    public static void M0004(int k) { II x = new II(k, 0), y = x; try { x.a++; if (k > 10) throw new ArgumentException(); x.b++; } catch (ArgumentException) { y = x; } finally { x.b += 10; } pair = x; wide = y.a * 1000L + y.b; }
    public static void M0005(int k) { IF x = new IF { a = k, b = F(k) }; IF y = x; x = default(IF); mixed = y; wide = x.a; }
    public static void M0006(int k) { IF x = new IF { a = 1, b = F(k) }; for (int i = 0; i < (k & 3); i++) { IF t = x; t.a += i; x = t; } mixed = x; }
    public static void M0007(int k) { FF x = new FF { a = F(k), b = F(k + 1) }; FF y = new FF { a = x.b, b = x.a }; floats = k > 0 ? y : x; }
    public static void M0008(int k) { One x = new One { s = names[(k & 0xff) % 3] }, y = x; for (int i = 0; i < (k & 3); i++) y.s = y.s + x.s; one = y; }
    public static void M0009(int k) { One x = new One { s = "x" }; try { x.s = names[k & 3]; } catch (IndexOutOfRangeException) { x.s = x.s + "!"; } one = x; }
    public static void M0010(int k) { Real x = new Real { d = F(k) }, y = x; for (int i = 0; i < (k & 3); i++) { Real t = y; t.d += 0.5; y = t; } real = k > 100 ? x : y; }
    public static void M0011(int k) { Real x = new Real { d = -0.0 }; if (k > 3) x.d = F(k); try { if ((k & 1) == 0) throw new ArgumentException(); x.d = -x.d; } catch (ArgumentException) { } real = x; }
    public static void M0012(int k) { wide = (long)k << 32 | (uint)~k; }
    public static void M0013(int k) { wide = (long)(uint)k << 32 | (long)k; }
    public static void M0014(int k) { var x = new Both { low = k, high = -k }; wide = x.whole; }
    public static void M0015(int k) { var x = new Both(); x.low = 0; x.high = k % 2 == 0 ? int.MinValue : 0x7ff80000 + k; number = x.real; }
    public static void M0016(int k) { var x = new Two { low = F(k), high = F(k + 1) }; wide = x.whole; }
    public static void M0017(int k) { var x = new Two { low = F(k + 1), high = F(k) }; number = x.real; }
    public static void M0018(int k) { var x = new Both { whole = k * 0x100000001L + 7 }; pair = new II(x.low, x.high); }
    public static void M0019(int k) { var x = new Both { real = k == 0 ? -0.0 : k * -1.25 }; var y = x; y.high ^= int.MinValue; number = y.real; wide = x.whole; }
    public static void M0020(int k) { number = BitConverter.Int64BitsToDouble((long)(0x7ff80000 | k & 0xfffff) << 32 | (uint)k); }
    public static void M0021(int k) { long b = BitConverter.DoubleToInt64Bits(k == 0 ? -0.0 : 1.0 / k); pair = new II((int)b, (int)(b >> 32)); }
    public static void M0022(int k) { Both x = default(Both); for (int i = 0; i < 2; i++) { if (i == 0) x.low = k; else x.high = x.low + 1; } wide = x.whole; }
    public static void M0023(int k) { FF x = new FF { a = F(k), b = F(k + 2) }; single = x.a; floats.b = x.b; floats.a = single; }
    public static void M0024(int k)
    {
        Wide8 w = new Wide8 { f = k + 1000L, s = "w" };
        Small1 sm = new Small1 { f = (byte)(k + 7), s = "s" };
        IBox b = sm;
        b.Inc(k);
        wide = b.Val() * 100L + sm.Val() * 10L + w.Val();
    }

    [MethodImpl(MethodImplOptions.NoInlining)] static void Fail(int k, int n) { if (k == n) throw new ArgumentException(); text += n; }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Log(string s) { text += s + ";"; }

    // A double that the build keeps as two halves on the stack, and that is then used through its address.
    public static void M0025(int k)
    {
        double d = 1.25; float f = 0.5f; int n = 1; text = "";
        d += f;
        try { Fail(k, 1); Log("in" + names[0] + "," + names[1]); d += 0.25; } finally { Log("f" + n); }
        Log("d" + d);
    }

    static double Half(int k)
    {
        double d = 2.5; int n = 1;
        try { Fail(k, 1); d *= 0.5; } finally { Log("f" + n); }
        Log("d" + d);
        return d;
    }

    public static void M0026(int k)
    {
        text = "";
        try { Log("v" + Half(k)); } finally { Log("z"); }
    }
}
