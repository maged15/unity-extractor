// Async methods that are finished at once, that fail, and that wait for each other; static properties of another library.
using System;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;

public static class T
{
    public static string log;

    [MethodImpl(MethodImplOptions.NoInlining)] static Task Done(int k) { if (k % 7 == 3) return Task.FromException(new InvalidOperationException("e" + k)); log += "d"; return Task.CompletedTask; }
    [MethodImpl(MethodImplOptions.NoInlining)] static Task<int> Number(int k) { if (k % 5 == 4) return Task.FromException<int>(new ArgumentException("n" + k)); return Task.FromResult(k * 3); }

    static async Task<int> Plain(int k) { await Done(k); int n = await Number(k); log += "n" + n; await Done(n); return n + 1; }
    static async Task<string> Guarded(int k)
    {
        string s = "s";
        try { await Done(k); s += await Number(k + 1); }
        catch (InvalidOperationException e) { log += e.Message; s += "c"; }
        finally { log += "f"; }
        return s + await Number(k);
    }
    static async Task Rounds(int k) { for (int i = 0; i < 4; i++) { await Done(k + i); log += i; } }

    static string End<R>(Task<R> t) { try { return "" + t.GetAwaiter().GetResult(); } catch (Exception e) { return e.GetType().Name + e.Message; } }

    public static string M0001(int k) { log = ""; return End(Plain(k & 63)); }
    public static string M0002(int k) { log = ""; return End(Guarded(k & 63)); }
    public static string M0003(int k) { log = ""; Task t = Rounds(k & 63); return log + t.IsFaulted; }
    public static int M0004(int k) { Gauge.Active = false; Gauge.Raise(-Gauge.Level); Gauge.Raise(k & 63); if (Gauge.Active) log = "a"; Gauge.Active = !Gauge.Active; return Gauge.Level + (Gauge.Active ? 100 : 0); }
}
