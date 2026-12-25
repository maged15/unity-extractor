using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;

// Properties whose hidden cache the compiler reads in place, small functions of the runtime, and calls that several ways share.
public interface IShape { int Area(int x); int Sides(); }
public class Square : IShape { public int Area(int x) { return x * x; } public int Sides() { return 4; } }
public class Strip : IShape { public int Area(int x) { return x * 2; } public int Sides() { return 2; } }

public struct Screen
{
    int width, height;
    long rate;
    public int Width { get { return width; } set { width = value; } }
    public int Height { get { return height; } set { height = value; } }
    public long Rate { get { return rate; } set { rate = value; } }
}

public struct Pair
{
    int first, second;
    public int First { get { return first; } set { first = value; } }
    public int Second { get { return second; } set { second = value; } }
}

public class Cache
{
    readonly Dictionary<string, string> table;
    readonly int most;
    public Cache(int most, IEqualityComparer<string> comparer) { this.most = most; table = new Dictionary<string, string>(comparer ?? EqualityComparer<string>.Default); }
    public int Put(string k, string v) { if (table.Count < most) table[k] = v; return table.Count; }
}

public class Slot<V> { public V Value; public int Age; }
public class Pool<V>
{
    public List<Slot<V>> Slots = new List<Slot<V>>();
    public int Add(V v) { Slots.Add(new Slot<V> { Value = v, Age = Slots.Count }); return Slots.Count; }
}
public class Row<V> { public Pool<int> Pool = new Pool<int>(); public V Name; }

public struct Big { public double Mantissa, Exponent, Rest; public Big(double m, double e, double r) { Mantissa = m; Exponent = e; Rest = r; } public static Big Of(int x) { return new Big(x, x * 2.0, x * 0.5); } }
public class Scaling
{
    public double Scale = 1.0; public int Level; public Big Start, Step;
    public Scaling(int level, Big start, Big step) { Level = level; Start = start; Step = step; }
    public Scaling(int level, Big start, Big step, double scale) : this(level, start, step) { Scale = scale; }
    public double Sum() { return Scale * (Level + Start.Mantissa + 2 * Start.Exponent + 3 * Start.Rest + 5 * Step.Mantissa + 7 * Step.Exponent + 11 * Step.Rest); }
}

public static class Helpers
{
    [ThreadStatic] static int mine;
    static int everybodys;
    [ThreadStatic] static List<int> seen;

    public static int Threads(int x)
    {
        mine += x; everybodys += 2 * x;
        (seen ?? (seen = new List<int>())).Add(x);
        int other = -1;
        var t = new System.Threading.Thread(() => { other = mine + (seen == null ? 100 : 200) + everybodys % 7; mine = 50; });
        t.Start(); t.Join();
        return mine * 1000 + other + seen.Count * 100000;
    }

    public static int Pools(int x) { var r = new Row<string> { Name = "n" + x }; r.Pool.Add(x); return r.Pool.Add(x + 1) * 10 + r.Name.Length + r.Pool.Slots[1].Age; }
    public static double Scalings(int x) { return new Scaling(x, Big.Of(x), new Big(x + 1, 2, 3)).Sum() + new Scaling(x + 1, new Big(x, x, x), Big.Of(3), 2.5).Sum(); }

    // several ways leave a struct in places of their own and go on together
    public static double Ways(int x)
    {
        Big b; Scaling s = null;
        if (x % 3 == 0) b = Big.Of(x + 1);
        else if (x % 3 == 1) { s = new Scaling(x, Big.Of(x), Big.Of(2)); b = Add(s.Start, s.Step); }
        else b = Add(Big.Of(x), Big.Of(x + 4));
        Big sum = b;
        for (int i = 0; i < (x & 3); i++) sum = i % 2 == 0 ? Add(sum, Big.Of(i)) : Add(Big.Of(3), sum);
        return sum.Mantissa + 10 * sum.Exponent + 100 * sum.Rest + (s == null ? 0 : s.Level);
    }
    [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
    static Big Add(Big a, Big b) { return new Big(a.Mantissa + b.Mantissa, a.Exponent + b.Exponent, a.Rest - b.Rest); }

    static readonly Cache Shared = new Cache(6, null);
    static readonly List<Screen> Screens = new List<Screen> {
        new Screen { Width = 1280, Height = 720, Rate = 60 }, new Screen { Width = 1600, Height = 900, Rate = 75 }, new Screen { Width = 1920, Height = 1080, Rate = 144 } };
    static readonly Dictionary<int, int?> Limits = new Dictionary<int, int?> { { 1, 720 }, { 2, null }, { 3, 1080 } };

    public static int SameDefault(int x)
    {
        var c = EqualityComparer<int>.Default;
        return c.Equals(x, 7) ? 1 : c.Equals(x, 8) ? 2 : 3;
    }

    public static int Order(int x)
    {
        var c = Comparer<int>.Default;
        return Math.Sign(c.Compare(x, 10)) + 3 * Math.Sign(c.Compare(10, x));
    }

    public static int Put(int x) { return new Cache(x & 7, null).Put("p" + x, "a") + new Cache(x & 1, EqualityComparer<string>.Default).Put("b", "d"); }

    public static int Kept(int x) { return x > 3 && x < 9 ? Shared.Put("e", "c") : 0; }

    public static int Nothing(int x)
    {
        IEnumerable<int> some = x % 2 == 0 ? Enumerable.Empty<int>() : new[] { x, x + 1 };
        int sum = 0;
        foreach (int y in some) sum += y;
        return sum;
    }

    public static long Setters(int x)
    {
        var s = new Screen { Width = x, Height = x + 1, Rate = x * 3L };
        var p = new Pair { First = x + 5, Second = x + 6 };
        return s.Width + 10L * s.Height + 100L * s.Rate + 1000L * p.First + 10000L * p.Second;
    }

    public static long Listed(int x)
    {
        long sum = 0;
        foreach (var s in Screens) if (s.Width > x) sum += s.Height * s.Rate;
        int? limit;
        return Limits.TryGetValue(x, out limit) ? sum + (limit ?? -5) : sum;
    }

    public static string Store(int x)
    {
        var a = new string[3];
        var b = new char[2];
        if (x < 0) throw new ArgumentException("negative");
        a[x % 5] = "x" + x;
        b[x % 3] = (char)(65 + x % 20);
        return a[0] + a[1] + a[2] + b[0] + b[1];
    }

    public static int Shape(int x)
    {
        IShape s = x % 3 == 0 ? new Square() : x % 3 == 1 ? (IShape)new Strip() : null;
        int n = x % 4 == 0 ? s.Area(x) : x % 4 == 1 ? s.Sides() : s.Area(x + 1);
        return n;
    }

    public static int Cast(int x)
    {
        object o = x % 3 == 0 ? (object)new Square() : x % 3 == 1 ? "text" : (object)new Strip();
        if (x > 100) return ((Square)o).Sides();
        var s = o as IShape;
        return s == null ? -1 : s.Sides();
    }

    public static int Closed(int x)
    {
        int sum = 0;
        IEnumerable<int> rows = x % 2 == 0 ? (IEnumerable<int>)new List<int> { x, 2, 3 } : new HashSet<int> { x, 5 };
        System.Collections.IEnumerable plain = rows;
        foreach (object o in plain) { if ((int)o == 3) throw new InvalidOperationException("three"); sum += (int)o; }
        foreach (int y in rows) sum += y;
        return sum;
    }
}

public struct Goal { public double High; public long Low; public int Unit; public static implicit operator Goal(int x) { return new Goal { High = x * 1.5, Low = x + 7L, Unit = x % 9 }; } }

public class Challenge                                                   // the field is given its value, then once more
{
    public int Id;
    public bool Done, Open;
    public Goal Target = 311040000;
    public Challenge(int id) { Id = id; Done = false; Open = false; Target = 311040000; }
}

public static class Twice
{
    [MethodImpl(MethodImplOptions.NoInlining)] static Challenge One(int x) { return new Challenge(x); }
    [MethodImpl(MethodImplOptions.NoInlining)] static Challenge Changed(int x) { var c = new Challenge(x); c.Target = x; return c; }      // the last one is not the constructor's

    public static string Made(int x)
    {
        Challenge a = One(x), b = Changed(x);
        return a.Id + " " + a.Target.High + " " + a.Target.Low + " " + a.Target.Unit + " " + b.Id + " " + b.Target.High + " " + b.Target.Low + " " + b.Target.Unit + (a.Done || b.Open ? "!" : "");
    }
}

public static class T
{
    public static string log = "";
    public static void M0001(int k) { log = ""; log += Helpers.SameDefault(k); }
    public static void M0002(int k) { log = ""; log += Helpers.Order(k); }
    public static void M0003(int k) { log = ""; log += Helpers.Put(k); }
    public static void M0004(int k) { log = ""; log += Helpers.Kept(k); }
    public static void M0005(int k) { log = ""; log += Helpers.Nothing(k); }
    public static void M0006(int k) { log = ""; log += Helpers.Setters(k); }
    public static void M0007(int k) { log = ""; log += Helpers.Listed(k); }
    public static void M0008(int k) { log = ""; log += Helpers.Store(k); }
    public static void M0009(int k) { log = ""; log += Helpers.Shape(k); }
    public static void M0010(int k) { log = ""; log += Helpers.Cast(k); }
    public static void M0011(int k) { log = ""; log += Helpers.Closed(k); }
    public static void M0012(int k) { log = ""; log += Helpers.Threads(k); }
    public static void M0013(int k) { log = ""; log += Helpers.Pools(k); }
    public static void M0014(int k) { log = ""; log += Helpers.Scalings(k); }
    public static void M0015(int k) { log = ""; log += Helpers.Ways(k); }
    public static void M0016(int k) { log = ""; log += Twice.Made(k); }
}
