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

    [MethodImpl(MethodImplOptions.NoInlining)] static void Say(string s) { log += s + ";"; }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Boom(int k, int at) { Say("b" + at); if (k == at) throw new Bad(k); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Mix(int n) { return (n * 7 + 3) & 255; }
    public sealed class Res : IDisposable { readonly string s; public Res(string s) { this.s = s; Say("+" + s); } public void Dispose() { Say("-" + s); } }
    public struct Seat : IDisposable { public int n; public Seat(int n) { this.n = n; Say("+" + n); } public void Dispose() { Say("-" + n); } }

    // a finally block at the end of a loop, whose way on leads back to where the loop's numbers are merged
    public static void M0012(int k)
    {
        log = ""; long n = 2; int[] seen = { k, 1, 2, 3 };
        try { Boom(k, 2); foreach (var y in new HashSet<int> { 1, k & 3, 9 }) { seen[0]++; try { Boom(k, 1); n++; } finally { Say("f"); } } } finally { Say("g" + count); }
        Boom(k, 1);
        Say("n" + n);
    }

    [MethodImpl(MethodImplOptions.NoInlining)] static int Rows(int k)
    {
        int n = k & 3; int[] seen = { 7, 8, 9, 10 }; string s = "x";
        { using var r = new Seat(1); foreach (var x in new List<int> { 5, 9, 0, 0 }) { seen[n & 3] = n; n = Mix(n); using (var q = new Res("q")) { s = s + "f"; } } }
        Say("n" + n);
        return n;
    }

    public static void M0013(int k) { log = ""; Say("r" + Rows(k)); }

    // null at the end of a way through a try block: nothing after it raises the error again
    public class Base { public int n; public virtual int V(int x) { n += x; return n; } }
    public sealed class More : Base { public override int V(int x) { return base.V(x + 1); } }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Late(int k)
    {
        int sum = 1; string s0 = "s"; Base[] all = { new More(), null }; Base own = all[k >> 4 & 1];
        try { sum += May(k, 9); { Base b = (k & 7) == 2 ? null : new More(); own.n += b.V(k); } } finally { sum++; Say("C" + sum); }
        Say("L" + sum);
        return s0;
    }

    public static void M0014(int k) { log = ""; try { Say("v" + Late(k)); } finally { Say("z"); } }

    // a loop that is nothing but a try block: its `finally` runs on every round
    static int left; static object gate = new object();
    static bool Again() { return left-- > 0; }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Spin(int k) { while (true) { try { Say("t"); if (Again()) continue; return; } finally { Say("f" + left); } } }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Locked(int k) { do { lock (gate) { Say(System.Threading.Monitor.IsEntered(gate) ? "in" : "out"); } Say(System.Threading.Monitor.IsEntered(gate) ? "held" : "free"); } while (Again()); }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Caught(int k) { while (Again()) { try { if ((left & 1) == k % 2) throw new Exception("e" + left); Say("ok"); } catch (Exception e) { Say(e.Message); } finally { Say("f"); } } }
    public static void M0015(int k) { log = ""; left = k & 3; Spin(k); }
    public static void M0016(int k) { log = ""; left = k & 3; Locked(k); Say(System.Threading.Monitor.IsEntered(gate) ? "held" : "free"); }
    public static void M0017(int k) { log = ""; left = k & 3; Caught(k); }

    // a read whose result nobody uses: only its range check is left in the machine code, and it still belongs to the try block
    [MethodImpl(MethodImplOptions.NoInlining)] static void Unread(int k, int[] a) { int i = k & 3; for (int j = 0; j < 2; j++) { Say("j" + i); try { i += a[(k + 23) % 6]; } finally { i = left; Say("f"); } } }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Guarded(int k, int[] a) { int i = 0; try { lock (gate) { i += a[(k + 8) % 6]; } } finally { Say(System.Threading.Monitor.IsEntered(gate) ? "held" : "free"); } return 5; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Swallowed(int k, int[] a) { int i = 0; try { i = a[k % 7]; } catch (IndexOutOfRangeException) { Say("caught"); } return k; }
    public static void M0018(int k) { log = ""; left = 1; Unread(k, new int[4]); }
    public static void M0019(int k) { log = ""; try { Say("" + Guarded(k, new int[4])); } finally { if (System.Threading.Monitor.IsEntered(gate)) System.Threading.Monitor.Exit(gate); } }
    public static void M0020(int k) { log = ""; Say("" + Swallowed(k, new int[4])); }

    // the handler writes a counter into a variable of its own and hands on only that one's address
    class Part { public int v; [MethodImpl(MethodImplOptions.NoInlining)] public int V(int k) { return v + k; } }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Counted(int k)
    {
        int n = 0, m = k & 3; object o = k; Part c;
        top: n++;
        try { if (o is int q) o = q + 1; int j = 0; inner: j++; try { c = k == 3 ? null : new Part(); m += c.V(k); if (j < 2) goto inner; } finally { Say("in" + j + " " + m); m = k; } }
        finally { Say("out" + n + " " + m); }
        if (n < 3) { o = null; goto top; }
        Say("end" + n + " " + m);
    }
    public static void M0021(int k) { log = ""; Counted(k); }

    // the clean-up code reaches the counter of its own loop through a pointer that it loads on every round
    class Shelf { public int v = 5; } static class Rack { public static Shelf shelf; public static int[] many; }
    [MethodImpl(MethodImplOptions.NoInlining)] static string Swept(int k)
    {
        int n = 1; long m = 2; float f = 0.5f; int[] a = new int[4]; string s = "s";
        try { Throw(k, 1); m += Rack.shelf.v; if (s.Length > 0 && (k & 7) == 0) throw new ArgumentException("t"); Say("in"); } finally { foreach (var x in new int[] { 1, 2, 3 }) { a[1] = Rack.shelf.v - n; f = f * 0.5f + (Rack.many[1] & 15); } }
        Say("m" + m);
        return s + a[1];
    }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Throw(int k, int n) { if (k % 5 == n) throw new InvalidOperationException("x" + n); }
    public static void M0022(int k) { log = ""; Rack.shelf = new Shelf(); Rack.many = new int[] { 4, 3, 2, 1 }; Say(Swept(k)); }

    // clean-up code that does its work and then throws: the compiler moves it into a function that always ends in an error
    static string told = "t"; static int[] spots = new int[4];
    [MethodImpl(MethodImplOptions.NoInlining)] static string Cut(string s) { return s.Length > 12 ? s.Substring(s.Length - 6) : s; }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Final(int k)
    {
        int i = k & 3; long l = spots[1] + spots[1];
        try { try { spots[i]++; } finally { told = Cut(told + (int)l); throw new ArgumentException("fin"); } } catch (Exception e) { Say("o" + e.GetType().Name); }
        Say(told);
    }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Final2(int k, int[] a)
    {
        try { try { a[k & 3]++; } finally { told = Cut(told + a[0]); spots[2] += k; throw new InvalidOperationException("fin" + k); } } catch (InvalidOperationException e) { Say(e.Message); }
        Say(told + spots[2]);
    }
    public static void M0023(int k) { log = ""; told = "t"; spots = new int[] { 1, 2, 3, 4 }; Final(k); }
    public static void M0024(int k) { log = ""; told = "t"; spots = new int[] { 1, 2, 3, 4 }; Final2(k, new int[3]); }

    // nothing is chosen for one number, and the error of using it belongs to the try block, although the same number is handed on right after it
    class Box { public int a = 1; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Take(int k) { log += "t"; if (k == 9) throw new Bad(k); return k; }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Chosen(int k, int n)
    {
        var box = new Box();
        try { Box c = k == n ? null : box; c.a += 2; log += Take(k); } catch (Exception e) { log += "c" + e.GetType().Name; }
        return box.a;
    }
    public static int M0025(int k) { log = ""; return Chosen(k & 15, 8); }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Chosen2(int k)
    {
        var box = new Box(); int i = 1;
        try { i += Take(k); } finally { log += "acc" + i; count = Math.Max(count, i); }
        try { try { { Box c = k == 24 ? null : box; c.a += 2; } try { i += Take(k); } finally { log += "in" + i; } if ((k & 7) == 7) throw new Bad(7); } finally { log += "f"; } } catch (Exception e) { log += "o" + e.GetType().Name; }
        return box.a + i;
    }
    public static int M0026(int k) { log = ""; count = 0; return Chosen2(k); }

    // the flag of the lock lies where the method only made room on the stack
    static readonly System.Random shared = new System.Random(5); [ThreadStatic] static System.Random own;
    [MethodImpl(MethodImplOptions.NoInlining)] static void Fill(char[] a)
    {
        if (a == null) throw new ArgumentNullException("a");
        var r = own;
        if (r == null) { int seed; lock (shared) seed = shared.Next(); own = r = new System.Random(seed); }
        for (int i = 0; i < a.Length; i++) a[i] = (char)(r.Next() % 256);
    }
    public static int M0027(int k) { log = ""; own = null; var a = (k & 7) == 7 ? null : new char[k & 7]; Fill(a); int n = 0; foreach (char c in a) n = n * 31 + (c > 255 ? 1 : 2); return n; }

    // the exact type of a caught error, asked for its own fields behind a filter, with another catch after it
    class Reply : Exception { public long code; public string more; public Reply(long c) : base("reply") { code = c; more = "m" + c; } }
    interface IMeter { int Read(int k); int Reset(); }
    class Meter : IMeter { public int n; public int Read(int k) { log += "r"; if (k > 40) throw new Reply(k * 10L); if (k < 0) throw new Bad(k); return n += k; } public int Reset() { n = 0; return 1; } }
    class Loud : IMeter { public int Read(int k) { log += "l" + k; return -k; } int IMeter.Reset() { log += "z"; return 2; } }
    static IMeter meter;
    [MethodImpl(MethodImplOptions.NoInlining)] static int Ask(int k)
    {
        try { int n = meter.Read(k); return n + meter.Reset(); }
        catch (Reply e) { if (e.code == 410) { log += e.more; return 1; } if (e.code > 500) { log += "big" + e.code; return 2; } log += e.Message; return (int)e.code; }
        catch (Exception e) { log += "e" + e.GetType().Name; return 3; }
    }
    public static int M0028(int k) { log = ""; meter = (k & 1) == 0 ? (IMeter)new Meter() : new Loud(); int n = Ask(k) + Ask(k * 5 + 1); meter = new Meter(); return n * 3 + Ask(41) + Ask(77) + Ask(-k - 1); }

    // two catch blocks of the same exception type in one method: Linux builds share their rethrow tail
    [MethodImpl(MethodImplOptions.NoInlining)] static int TwoCatches(int k)
    {
        int r = 0;
        try { r += May(k, 1); } catch (Bad e) { log += "a" + e.code; r += 10; }
        try { r += May(k, 2); } catch (Bad e) { log += "b" + e.code; r += 20; }
        return r;
    }
    public static int M0029(int k)
    {
        log = ""; k = K(k);
        int r = -1;
        try { r = TwoCatches(k); }
        catch (Exception e) { log += e.GetType().Name + e.Message; }
        return r;
    }

    // the finally block works on a variable that the loop goes on with
    public static long M0030(int k)
    {
        long l = 71; int n = 0;
        using (var e = ((IEnumerable<int>)new[] { k & 7, 2, 5 }).GetEnumerator()) while (e.MoveNext()) { int at = e.Current; try { object o = k == 8 ? (object)"no" : (object)k; n += (int)o; } finally { l = unchecked(l * 1000003L); } }
        return l;
    }
    public static int M0031(int k)
    {
        int a = 1, b = k, i = 0; log = "";
        while (i < 4) { try { if (i == k) throw new Bad(k); log += b; } catch (Bad e) { log += "x" + e.code; } finally { int c = a + b; a = b; b = c; i++; } }
        return a * 100 + b;
    }
}
