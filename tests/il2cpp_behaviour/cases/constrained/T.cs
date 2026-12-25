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
}
