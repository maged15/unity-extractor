using System.Collections.Generic;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;

// methods of a struct that code reaches through an interface or through Object, and code shared by all reference types
public interface IStep { bool Next(ref int n); int Count { get; } }
public interface IStep<TValue> { TValue Get(TValue other); }

public struct Up : IStep, IStep<int>, IStep<string>
{
    public int at, end;
    public bool Next(ref int n) { n += at++; return at < end; }
    public int Count { get { return end - at; } }
    int IStep<int>.Get(int other) { return at + other; }
    string IStep<string>.Get(string other) { return other + at; }
    public override int GetHashCode() { return at * 31 + end; }
    public override string ToString() { return at + "/" + end; }
}

public struct Plain : IStep
{
    public int left;
    public bool Next(ref int n) { n -= left; return --left > 0; }
    public int Count { get { return left; } }
}

public class RefStep : IStep
{
    public int at;
    public bool Next(ref int n) { n += at * 2; at++; return at < 4; }
    public int Count { get { return at; } }
}

public struct Wide : IStep
{
    public long a, b, c, d;
    public bool Next(ref int n) { a += b; c++; n += (int)a; return c < 4; }
    public int Count { get { return (int)(a + c); } }
}

public struct Big : System.IComparable<Big>
{
    public long a, b, c;
    public int CompareTo(Big other) { int r = a.CompareTo(other.a); if (r != 0) return r; r = b.CompareTo(other.b); return r != 0 ? r : c.CompareTo(other.c); }
}

public class Holder<TItem>
{
    public TItem a, b;
    [MethodImpl(MethodImplOptions.NoInlining)]
    public void CopyAndClear(TItem x) { a = x; b = a; a = default(TItem); }
}

public struct WithRef
{
    public byte tag;
    public string text;
    public int num;
    public string Show() { return tag + ":" + (text ?? "null") + ":" + num; }
}

public static class T
{
    public static int i, j;
    public static string s;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run<TStep, TTag>(TStep step, TTag tag) where TStep : struct, IStep where TTag : class
    {
        int n = tag == null ? 100 : 0;
        for (int k = 0; k < 9 && step.Next(ref n); k++) ;
        return n * 10 + step.Count;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Advance<TStep>(ref TStep step, ref int n) where TStep : IStep
    {
        step.Next(ref n);
    }

    // the saved value is called after the variable it came from was given another one
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Swapped<TStep>(ref TStep a, TStep b, ref int n) where TStep : IStep
    {
        TStep old = a; a = b;
        old.Next(ref n);
        return n * 100 + old.Count * 10 + a.Count;
    }

    // the saved value is read after the argument itself was changed, and the other way round
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Before<TStep>(TStep a, ref int n) where TStep : IStep
    {
        TStep old = a;
        a.Next(ref n); a.Next(ref n);
        return n * 100 + old.Count * 10 + a.Count;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int After<TStep>(TStep a, ref int n, List<TStep> kept) where TStep : IStep
    {
        TStep old = a;
        old.Next(ref n); kept.Add(a); kept.Add(old); a.Next(ref n);
        return n * 100 + old.Count * 10 + a.Count + kept[0].Count * 1000 + kept[1].Count * 10000;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Twice<TStep>(ref TStep a, ref TStep b, ref int n) where TStep : IStep
    {
        TStep x = a, y = b; a = y; b = x;
        x.Next(ref n); a.Next(ref n); y.Next(ref n);
        return n * 1000 + a.Count * 100 + b.Count * 10 + x.Count + y.Count;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static bool Between<TVal>(TVal v, TVal lo, TVal hi) where TVal : System.IComparable<TVal>
    {
        return v.CompareTo(lo) >= 0 && v.CompareTo(hi) < 0;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int SumList<TVal>(List<TVal> items)
    {
        int n = 0;
        foreach (var item in items) n += item == null ? 0 : item.GetHashCode();
        return n;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static string Say<TStep, TTag>(TStep step, TTag tag) where TStep : struct where TTag : class
    {
        return step.ToString() + step.GetHashCode() + (tag == null);
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static TValue Ask<TStep, TValue>(TStep step, TValue v) where TStep : struct, IStep<TValue> { return step.Get(v); }

    static async Task<int> Later(int k)
    {
        i += k;
        await Task.CompletedTask;
        i *= 2;
        if (k == 3) throw new System.InvalidOperationException("three");
        return i + await Task.FromResult(k);
    }

    public static void M0001(int k) { i = Run(new Up { at = k, end = 6 }, "a"); j = Run(new Up { at = 1, end = k }, (string)null); }
    public static void M0002(int k) { i = Run(new Plain { left = k }, "a"); j = Run(new Plain { left = 3 }, new List<int>()); }
    public static void M0003(int k) { s = Say(new Up { at = k, end = 6 }, "a"); }
    public static void M0004(int k) { i = Ask(new Up { at = k }, 4); s = Ask(new Up { at = k }, "v"); }
    public static void M0005(int k) { var t = Later(k); j = t.IsFaulted ? -1 : t.Result; }
    public static void M0006(int k) { int n = k; var u = new Up { at = k, end = 6 }; Advance(ref u, ref n); IStep r = new RefStep { at = k }; Advance(ref r, ref n); i = n + u.at; j = r.Count; }
    public static void M0007(int k) { i = Between(new Big { a = k, b = 2, c = 1 }, new Big { a = 1, b = 0, c = 0 }, new Big { a = 5, b = 0, c = 0 }) ? 1 : 0; j = Between(k, 1, 5) ? 1 : 0; }
    public static void M0008(int k) { i = SumList(new List<int> { k, k + 1, k + 2 }); j = SumList(new List<string> { "a", null, "b" }); }
    public static void M0009(int k) { int n = k; IStep a = new RefStep { at = k }, b = new RefStep { at = k + 5 }; i = Swapped(ref a, b, ref n); var u = new Up { at = k, end = 9 }; j = Swapped(ref u, new Up { at = 7, end = 8 }, ref n); }
    public static void M0010(int k) { int n = k; i = Before(new Up { at = k, end = 9 }, ref n); j = Before(new RefStep { at = k }, ref n); s = "" + Before(new Wide { a = k, b = 3 }, ref n); }
    public static void M0011(int k) { int n = k; i = After(new Up { at = k, end = 9 }, ref n, new List<Up>()); j = After(new RefStep { at = k }, ref n, new List<RefStep>()); s = "" + After(new Wide { a = k, b = 3 }, ref n, new List<Wide>()); }
    public static void M0012(int k) { int n = k; var a = new RefStep { at = k }; var b = new RefStep { at = k + 9 }; i = Twice(ref a, ref b, ref n) + a.at; var c = new Wide { a = k, b = 2 }; var d = new Wide { a = k + 4, b = 5 }; j = Twice(ref c, ref d, ref n); }
    public static void M0013(int k)
    {
        var hs = new Holder<WithRef>();
        hs.CopyAndClear(new WithRef { tag = (byte)(k & 255), text = "t" + k, num = k * 3 });
        var hc = new Holder<RefStep>();
        hc.CopyAndClear(new RefStep { at = k });
        s = hs.a.Show() + "|" + hs.b.Show() + "|" + (hc.a == null) + "|" + hc.b.Count;
    }
}
