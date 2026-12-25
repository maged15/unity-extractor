// Exceptions on their way: finally blocks inside try blocks, handlers that pass on what they do not take, and calls in a try block
// that the C++ compiler knows never raise anything (mathematics, room for an exception, copies).
using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;

public static class T
{
    public static string log;
    public static float got;
    public static int count;

    public sealed class Bad : Exception { public int code; public Bad(int code) : base("bad " + code) { this.code = code; } }

    public struct Row : IDisposable { public int n; public void Dispose() { log += "d" + n; if (n == 7) throw new Bad(70); } }

    [MethodImpl(MethodImplOptions.NoInlining)] static int May(int k, int at)
    {
        log += "m" + at;
        if (k == at) throw new Bad(k);
        if (k == at + 100) throw new InvalidOperationException("i" + at);
        if (k == at + 200) throw new ArgumentException("a" + at);
        return k + at;
    }

    [MethodImpl(MethodImplOptions.NoInlining)] static float F(int k) { return k * 0.75f - 3f; }

    static readonly int[] Ks = { 0, 1, 2, 3, 101, 102, 103, 201, 202, 203, 7 };
    static int K(int k) { return Ks[(k & 0x7fffffff) % Ks.Length]; }

    // a finally block inside a try block with a handler
    public static void M0001(int k)
    {
        log = ""; k = K(k);
        try { try { May(k, 1); log += "x"; } finally { log += "f"; May(k, 2); } log += "y"; }
        catch (Bad e) { log += "c" + e.code; }
        log += "z";
    }

    // the same with a way out from the middle, and two kinds of handlers
    public static int M0002(int k)
    {
        log = ""; k = K(k);
        try
        {
            try { if (May(k, 1) == 3) return 5; log += "x"; }
            finally { log += "f"; }
            May(k, 3);
        }
        catch (Bad e) { log += "c" + e.code; return 6; }
        catch (InvalidOperationException e) { log += e.Message; }
        return 7;
    }

    // mathematics between calls that may raise something
    public static void M0003(int k)
    {
        log = ""; got = 0; int q = K(k);
        try
        {
            May(q, 1);
            got = (float)(Math.Sqrt(Math.Abs(F(k))) + Math.Ceiling(F(k)) * Math.Acos(Math.Max(-1f, Math.Min(1f, F(k)))));
            May(q, 2);
            got += (float)Math.Sin(got);
        }
        catch (Bad e) { got += e.code; }
        log += "z";
    }

    // a loop in a try block, with something to dispose of in it
    public static void M0004(int k)
    {
        log = ""; count = 0; k = K(k);
        try
        {
            for (int i = 0; i < 4; i++)
                using (var r = new Row { n = i == 2 ? k : i })
                {
                    if (i == 1) continue;
                    count += May(k, i);
                    if (k == 3 && i == 2) break;
                }
        }
        catch (InvalidOperationException e) { log += e.Message; count = -count; }
    }

    // passed on by hand, wrapped and unchanged
    public static void M0005(int k)
    {
        log = ""; k = K(k);
        try
        {
            try { May(k, 1); May(k, 2); }
            catch (Bad e) { log += "w"; throw new InvalidOperationException("was " + e.Message); }
            catch (ArgumentException) { log += "r"; throw; }
        }
        catch (InvalidOperationException e) { log += e.Message; }
    }

    // over a list, whose enumerator is disposed of
    public static int M0006(int k)
    {
        log = ""; k = K(k); int sum = 0; var l = new List<int> { 1, 2, 3 };
        try { foreach (int n in l) { sum += May(k, n); if (k == 7 && n == 2) return sum; } }
        catch (Exception e) { log += e.Message; }
        return -sum;
    }

    // what a handler leaves to a caller, in a finally block that changes a result
    public static int M0007(int k)
    {
        log = ""; k = K(k); int n = 1;
        try { n += May(k, 1); n *= 2; }
        catch (ArgumentException) { n = 50; }
        finally { count = n; log += "f"; }
        return n;
    }

    // a try block in a handler and one in a finally block
    public static void M0008(int k)
    {
        log = ""; k = K(k);
        try { May(k, 1); }
        catch (Bad) { try { May(k + 1, 2); } catch (Bad e) { log += "i" + e.code; } finally { log += "g"; } }
        finally { try { May(k, 3); } catch (InvalidOperationException) { log += "o"; } }
    }

    [MethodImpl(MethodImplOptions.NoInlining)] static object Boxed(int k) { return k == 2 ? "no" : k == 3 ? null : k == 1 ? (object)2.5f : k; }

    // a cast that fails in a try block, of a value that is used only behind it (one that nobody uses is not made in the build at all)
    public static void M0010(int k)
    {
        log = ""; int n = 1, i = 0;
        while (i++ < 3)
        {
            try { log += "t" + i; n += (int)Boxed(k & 3); }
            finally { count = n & 7; log += "f" + i; }
        }
        log += n;
    }

    // a handler inside a try block with a finally block, which passes on what it does not take
    public static void M0011(int k)
    {
        log = ""; k = K(k);
        try { May(k, 3); try { May(k, 2); if ((k & 3) == 1) throw new InvalidOperationException("t"); log += "q"; } catch (Exception e) when (count > 3) { log += "h" + e.Message; } count = 5; }
        finally { log += "f"; }
        log += "z";
    }
}
