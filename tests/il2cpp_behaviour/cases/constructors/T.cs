// Constructors that share one call on several ways, and base constructors that are part of the class's own in one place and not in the other.
using System;

public class Thing : Exception { public int code = 5; public Thing(string m) : base(m) { } public Thing(string m, int c) : base(m) { code = c; } public Thing(string m, Exception e, int c) : base(m, e) { code = c * 2; } }
public class More : Thing { public string more = "m"; public More(string m) : base(m) { } public More(string m, string x) : base(m, 9) { more = x; } public More(string m, int c, string x) : base(m, c) { more = x; } }
public class Box { public int a = 3, b; public Box(int x) { b = x; } }
public class Crate : Box { public string n; public Crate(int x, string s) : base(x) { n = s; } }
public class Chest : Crate { public int z; public Chest(int x) : base(x, "chest") { z = x + 1; } public Chest(int x, int y) : base(y, "two") { a = x; z = 7; } }

public static class T
{
    public static int i;
    public static string s;
    public static object o;

    static string Text(int k) => k % 3 == 0 ? null : "t" + k;
    static void Look(Action f) { try { f(); s = "none"; } catch (More e) { s = "More " + e.Message + e.code + e.more; } catch (Thing e) { s = "Thing " + e.Message + e.code + (e.InnerException == null); } catch (ArgumentException e) { s = e.GetType().Name + e.Message + e.ParamName; } }

    static void Two(string a, string b, int k) { if (a == null) throw new ArgumentNullException("a"); if (b == null) throw new ArgumentNullException("b"); if (k < 0) throw new ArgumentOutOfRangeException("k"); if (k > 9) throw new ArgumentOutOfRangeException("k", "too much"); i = a.Length + b.Length + k; }
    static void Three(string a, int k) { if (a == null) throw new Thing("no a"); if (k < 0) throw new Thing("below", k); if (k == 4) throw new Thing("four", new Exception("in"), k); if (k > 7) throw new Thing("above", k); i = k; }
    static void Four(string a, int k) { if (a == null) throw new More("no a"); if (k < 0) throw new More("below", "x"); if (k > 5) throw new More("above", k, a); if (k == 3) throw new More("three"); i = -k; }

    public static void M0000(int k) { Look(() => Two(Text(k), Text(k + 1), k)); }
    public static void M0001(int k) { Look(() => Three(Text(k), k)); }
    public static void M0002(int k) { Look(() => Four(Text(k), k)); }
    public static void M0003(int k) { Two(Text(k), Text(k + 1), k); }
    public static void M0004(int k) { Three(Text(k), k); }
    public static void M0005(int k) { Four(Text(k), k); }
    public static void M0006(int k) { Box b = (k & 1) == 0 ? new Box(k) : new Box(k + 9); i = b.a * 100 + b.b; }
    public static void M0007(int k) { Box b = k < 0 ? new Chest(k) : k > 5 ? new Chest(k, 4) : new Crate(k, "c"); i = b.a * 100 + b.b; s = ((Crate)b).n + (b is Chest c ? c.z : -1); }
    public static void M0008(int k) { Crate b; if (k % 2 == 0) { b = new Crate(k, "even"); i = 1; } else { b = new Crate(-k, "odd"); i = 2; } s = b.n + b.b; }
    public static void M0009(int k) { var b = new Chest[3]; for (int n = 0; n < 3; n++) b[n] = n == k ? new Chest(n) : new Chest(n, k); s = b[0].n + b[1].n + b[2].n + b[2].z; }
}
