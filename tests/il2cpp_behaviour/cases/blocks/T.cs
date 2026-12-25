// Structs so large that the compiler copies them with one instruction, and loops that compare before they go round.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    public static string log = "";
    static void Say(object o) { log += o + " "; }

    struct Part { public long a, b; public float f; public int n; }
    struct Large { public int id; public string name; public double d; public Part p, q, r; public int[] list; public Part s, t, u; public byte last; }
    class Holder { public int before = 7; public Large large; public int after = 9; }

    static Large[] many = new Large[3];
    static Holder holder;
    static int[][] rows;

    static Large Make(int k)
    {
        var x = new Large { id = k, name = "n" + k, d = k * 0.5, last = (byte)k, list = new int[] { k, k + 1 } };
        x.p.a = k * 3L; x.q.b = 1L << (k & 40); x.r.f = k / 3f; x.s.n = ~k; x.t.a = -k; x.u.n = k ^ 5;
        return x;
    }
    static string Show(in Large x) { return x.id + x.name + x.d + "," + x.p.a + "," + x.q.b + "," + x.r.f + "," + x.s.n + "," + x.t.a + "," + x.u.n + "," + x.list?.Length + "," + x.last; }

    [MethodImpl(MethodImplOptions.NoInlining)] static int Take(Large x) { x.id++; x.u.n += x.id; return x.u.n + (int)x.p.a; }
    [MethodImpl(MethodImplOptions.NoInlining)] static Large Give(Large x, int k) { x.t.a += k; x.last = 3; return x; }

    public static void M0001(int k) { log = ""; var x = Make(k); Say(Take(x)); Say(Show(x)); }
    public static void M0002(int k) { log = ""; var x = Make(k); var y = Give(x, 4); y.p.n = 8; Say(Show(x)); Say(Show(y)); Say(y.p.n); }
    public static void M0003(int k) { log = ""; many[k & 1] = Make(k); many[2] = many[k & 1]; many[k & 1].name = "gone"; Say(Show(many[2])); Say(many[k & 1].name); }
    public static void M0004(int k) { log = ""; holder = new Holder(); var x = Make(k); holder.large = x; x.d = 1; Say(holder.before); Say(Show(holder.large)); Say(holder.after); var back = holder.large; back.q.a = 6; Say(back.q.a - holder.large.q.a); }
    public static void M0005(int k) { log = ""; object o = Make(k); var x = (Large)o; x.id = -1; Say(Show((Large)o)); Say(x.id); }
    public static void M0006(int k)
    {
        log = ""; var x = Make(k); Large y = default;
        try { y = x; if ((k & 3) == 1) throw new InvalidOperationException("a"); y.id = 100; }
        catch (InvalidOperationException e) { Say(e.Message); y.last = 77; }
        finally { x = y; }
        Say(Show(x));
    }
    public static void M0007(int k)
    {
        log = ""; rows = new int[4][]; int sum = 0;
        for (int i = 0; i < rows.Length; i++) rows[i] = new int[(k + i) & 3];
        for (int i = 0; i < rows.Length; i++) for (int j = 0; j < rows[i].Length; j++) { rows[i][j] = i * j + k; sum += rows[i][j] ^ rows.Length; }
        for (int i = 0; i < rows.Length; i++) { if (rows[i].Length == 0) continue; sum = sum * 3 + rows[i][rows[i].Length - 1]; }
        Say(sum);
    }
}
