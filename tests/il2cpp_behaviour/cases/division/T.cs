// Divisions of long and ulong by a constant: compilers write them as a multiplication and shifts.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    public static string log = "";
    static void Say(string s) { log += s + ";"; }
    static readonly long[] numbers = { 0, 1, -1, 2, -2, 47, 48, -47, -48, 99, 100, 101, -99, -100, -101, long.MaxValue, long.MinValue, long.MaxValue - 1, long.MinValue + 1, 123456789012345678, -123456789012345678, 864000000000, -864000000000, 1L << 62 };
    static long N(int k) { return numbers[(k & 1023) % numbers.Length]; }

    [MethodImpl(MethodImplOptions.NoInlining)] static string Small(long n) { return n / 3 + "," + n / 5 + "," + n / 6 + "," + n / 7 + "," + n / 10 + "," + n / 48 + "," + n / 100; }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Large(long n) { return n / 1000003 + "," + n / 10000000 + "," + n / 864000000000 + "," + n / 1000000000000000003; }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Negative(long n) { return n / -3 + "," + n / -5 + "," + n / -7 + "," + n / -48 + "," + n / -100 + "," + n / -1000003; }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Rest(long n) { return n % 3 + "," + n % 7 + "," + n % 80 + "," + n % 100 + "," + n % -48 + "," + (n % 60 == 0); }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Unsigned(ulong n) { return n / 3 + "," + n / 5 + "," + n / 10 + "," + n / 12 + "," + n / 1000003 + "," + n % 10; }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Odd(ulong n) { return n / 7 + "," + n / 100 + "," + n % 7; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Clock(long ticks) { return (int)(ticks / TimeSpan.TicksPerSecond % 60) + (int)(ticks / -TimeSpan.TicksPerHour); }

    public static void M0001(int k) { log = ""; Say(Small(N(k))); }
    public static void M0002(int k) { log = ""; Say(Large(N(k))); }
    public static void M0003(int k) { log = ""; Say(Negative(N(k))); }
    public static void M0004(int k) { log = ""; Say(Rest(N(k))); }
    public static void M0005(int k) { log = ""; Say(Unsigned((ulong)N(k))); }
    public static void M0006(int k) { log = ""; Say(Odd((ulong)N(k))); }
    public static void M0007(int k) { log = ""; Say("" + Clock(N(k))); }
}
