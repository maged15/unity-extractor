// Range checks of the same array one after the other, where the second place only looks like the first: (byte)k is another place than k.
// Places beyond 32 bits are left out: Il2Cpp checks the lower 32 bits of a long alone, so the build already does something else than C#.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    static readonly int[] few = Made(300), small = Made(5);
    static int[] Made(int n) { var a = new int[n]; for (int i = 0; i < n; i++) a[i] = Value(i); return a; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Value(int i) { return i * 7 + 1; }
    static string log;

    [MethodImpl(MethodImplOptions.NoInlining)] static int ByteAfter(int[] a, int k) { int x = a[k]; return a[(byte)k] + (x & 0); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int ByteOnly(int[] a, int k) { a[k].GetHashCode(); return a[(byte)k]; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int ByteBefore(int[] a, int k) { int x = a[(byte)k]; return x * 3 + a[k]; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int ShortAfter(int[] a, int k) { if (k >= a.Length) log += "big"; int x = a[k]; a[(short)k] = 5; return x; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int SbyteAfter(int[] a, int k) { int x = a[k]; return x + a[(sbyte)k]; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int LongAfter(int[] a, long k) { int x = a[k]; return x + a[(int)k]; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Added(int[] a, int k) { int x = a[k + 1]; return x + a[(byte)(k + 1)] + a[k]; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int New(int k) { var a = new int[200]; a[(byte)k] = 3; return a[k & 127] + a[(sbyte)k]; }

    public static int M0000(int k) { return ByteAfter(few, k * 40); }
    public static int M0001(int k) { return ByteOnly(few, k * 40); }
    public static int M0002(int k) { return ByteBefore(few, k * 40); }
    public static string M0003(int k) { log = ""; return ShortAfter(Made(300), k * 65) + log; }
    public static int M0004(int k) { return SbyteAfter(few, k * 20); }
    public static int M0005(int k) { return LongAfter(few, (long)(k % 1000) * 40); }
    public static int M0006(int k) { return Added(few, k * 40 - 1); }
    public static int M0007(int k) { return New(k * 11); }
    public static int M0008(int k) { return ByteAfter(small, 256 + k); }
    public static int M0009(int k) { return ByteOnly(small, 256 + k); }
    public static string M0010(int k)
    {
        log = "";
        try { log += ByteOnly(small, 256 + k); } catch (IndexOutOfRangeException) { log += "range"; } finally { log += "f"; }
        return log;
    }
}
