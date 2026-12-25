// `checked` arithmetic. Conversions are only tried with numbers that are not negative: Il2Cpp tests the upper limit alone, so for
// `checked((uint)-1)` the build already behaves in another way than C# does.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    public static string log;
    static int sum;

    [MethodImpl(MethodImplOptions.NoInlining)] static int Add(int a, int b) { return checked(a + b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Sub(int a, int b) { return checked(a - b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Mul(int a, int b) { return checked(a * b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static long AddLong(long a, long b) { return checked(a + b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static long SubLong(long a, long b) { return checked(a - b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static long MulLong(long a, long b) { return checked(a * b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static uint AddUint(uint a, uint b) { return checked(a + b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static uint SubUint(uint a, uint b) { return checked(a - b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static uint MulUint(uint a, uint b) { return checked(a * b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static ulong AddUlong(ulong a, ulong b) { return checked(a + b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static ulong SubUlong(ulong a, ulong b) { return checked(a - b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static ulong MulUlong(ulong a, ulong b) { return checked(a * b); }
    [MethodImpl(MethodImplOptions.NoInlining)] static byte ToByte(int a) { return checked((byte)a); }
    [MethodImpl(MethodImplOptions.NoInlining)] static short ToShort(int a) { return checked((short)a); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int ToInt(long a) { return checked((int)a); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int FromUint(uint a) { return checked((int)a); }
    [MethodImpl(MethodImplOptions.NoInlining)] static long FromUlong(ulong a) { return checked((long)a); }

    static int Big(int k) { return (k & 1) == 0 ? int.MaxValue - 20 + (k & 63) : int.MinValue + 20 - (k & 63); }

    public static int M0001(int k) { return Add(Big(k), k & 31); }
    public static int M0002(int k) { return Sub(Big(k), k & 31); }
    public static int M0003(int k) { return Mul(k, 60000000); }
    public static long M0004(int k) { return AddLong((k & 1) == 0 ? long.MaxValue - 9 : long.MinValue + 9, k & 31); }
    public static long M0005(int k) { return SubLong((k & 1) == 0 ? long.MaxValue - 9 : long.MinValue + 9, k & 31); }
    public static long M0006(int k) { return MulLong(k, 1L << 59); }
    public static uint M0007(int k) { return AddUint(uint.MaxValue - 9, (uint)k & 31); }
    public static uint M0008(int k) { return SubUint(9, (uint)k & 31); }
    public static uint M0009(int k) { return MulUint(1u << 28, (uint)k & 31); }
    public static ulong M0010(int k) { return AddUlong(ulong.MaxValue - 9, (ulong)(k & 31)); }
    public static ulong M0011(int k) { return SubUlong(9, (ulong)(k & 31)); }
    public static ulong M0012(int k) { return MulUlong(1ul << 60, (ulong)(k & 31)); }
    public static byte M0013(int k) { return ToByte((k & 31) * 16); }
    public static short M0014(int k) { return ToShort((k & 31) * 2000); }
    public static int M0015(int k) { return ToInt((long)(k & 31) << 28); }
    public static int M0016(int k) { return FromUint((uint)(k & 31) << 27); }
    public static long M0017(int k) { return FromUlong((ulong)(k & 31) << 59); }

    // caught in the method that calculates, and with clean-up code around it
    [MethodImpl(MethodImplOptions.NoInlining)] static int Caught(int k)
    {
        try { int n = checked(Big(k) + (k & 31)); log += "n" + n; return n; }
        catch (OverflowException) { log += "o"; return -1; }
        finally { log += "f"; sum += k; }
    }
    public static int M0018(int k) { log = ""; sum = 1; int n = Caught(k); log += sum; return n; }
    public static int M0019(int k)
    {
        log = ""; int n = 1;
        checked { for (int i = 0; i < (k & 63); i++) { n *= 3; log += "."; } }
        return n;
    }
}
