// Writes that change a part of a field, or several fields at once.
using System;
using System.Runtime.InteropServices;

[Flags] public enum Marks { None = 0, Low = 1, Byte = 0x10, Next = 0x1000, Third = 0x200000, Top = unchecked((int)0x80000000) }

[StructLayout(LayoutKind.Explicit)]
public struct Either
{
    [FieldOffset(0)] public int kind;
    [FieldOffset(4)] public byte small;
    [FieldOffset(4)] public short mid;
    [FieldOffset(4)] public int whole;
    [FieldOffset(4)] public float real;
    [FieldOffset(4)] public long wide;
    [FieldOffset(4)] public double broad;
}

public class Sheet
{
    public byte first; public Marks marks; public float turn; public double far; public string name; public ulong mask; public string note; public bool on; public Either one; public int last;
    public string Show() => first + ";" + (int)marks + ";" + turn + ";" + far + ";" + name + ";" + mask + ";" + note + ";" + on + ";" + one.kind + ":" + one.wide + ";" + last;
}

public static class T
{
    public static string got;
    static Sheet New(int k) => new Sheet { first = (byte)k, marks = (Marks)(k * 0x01010101), turn = k * 0.5f, far = -k, name = "n" + k, mask = (ulong)k * 0x0102030405060708UL, note = "o" + k, on = k > 0, one = new Either { kind = 1, wide = k * 0x0101010101L }, last = k };

    public static void M0000(int k) { var s = New(k); s.marks |= Marks.Next; got = s.Show(); }
    public static void M0001(int k) { var s = New(k); s.marks &= ~Marks.Third; got = s.Show(); }
    public static void M0002(int k) { var s = New(k); s.marks ^= Marks.Top; got = s.Show(); }
    public static void M0003(int k) { var s = New(k); if (k > 2) s.marks |= Marks.Byte; else s.marks &= ~Marks.Next; s.marks ^= Marks.Third; got = s.Show(); }
    public static void M0004(int k) { var s = New(k); s.turn = -s.turn; got = s.Show(); s.far = -s.far; got += s.Show(); }
    public static void M0005(int k) { var s = New(k); s.mask |= 0x4000000000UL; s.mask &= ~0x0200000000000000UL; got = s.Show(); }
    public static void M0006(int k) { var s = New(k); s.one.small = (byte)(k * 7); got = s.Show(); s.one.mid = (short)(k * 777); got += s.Show(); }
    public static void M0007(int k) { var s = New(k); s.one.whole = k * 77777; got = s.Show(); s.one.real = k * 1.25f; got += s.Show(); }
    public static void M0008(int k) { var s = New(k); s.one.kind = 9; s.one.whole = 0; got = s.Show(); }
    public static void M0009(int k) { var s = New(k); s.one = new Either { kind = 9, whole = 3 }; got = s.Show(); }
    public static void M0010(int k) { var s = New(k); s.turn = 0; s.far = 0; s.name = null; s.mask = 0; s.note = null; got = s.Show(); }
    public static void M0011(int k) { var s = New(k); s.name = null; s.mask = 0; s.note = null; s.on = false; got = s.Show(); }
    public static void M0012(int k) { var s = New(k); s.marks = 0; s.turn = 0; s.far = 0; s.name = null; s.mask = 0; s.note = null; s.on = false; s.last = k + 1; got = s.Show(); }
    public static void M0013(int k) { var s = New(k); s.one.broad = k * 0.1; s.one.small ^= 0x55; got = s.Show(); }
    static void Set(ref Either e, byte v) { e.small = v; }
    static void Set(ref Either e, short v) { e.mid = v; }
    static void Set(ref Either e, float v) { e.real = v; }
    public static void M0014(int k) { var s = New(k); Set(ref s.one, (byte)k); got = s.Show(); Set(ref s.one, (short)(k * 300)); got += s.Show(); Set(ref s.one, k * 0.75f); got += s.Show(); }
    static Marks all;
    public static void M0015(int k) { all = (Marks)k; all |= Marks.Next | Marks.Low; all &= ~Marks.Byte; got = ((int)all).ToString(); }

    // structs of the runtime whose fields cannot be named: only a copy of the whole will do
    public class Purse { public decimal money = 1.5m; public decimal[] all = { 1m, 2.25m, -3m }; public Either either; public DateTime day = new DateTime(2001, 2, 3); public Guid id = new Guid(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11); }
    static decimal kept = 7.75m, other = 0.125m;
    static Purse purse = new Purse();
    static decimal Sum(decimal a, decimal b) => a + b;
    public static void M0016(int k) { decimal d = k > 3 ? kept : other; got = Sum(d, k).ToString(System.Globalization.CultureInfo.InvariantCulture); }
    public static void M0017(int k) { purse.money = kept; kept = purse.all[(k & 0x7fffffff) % 3]; got = Sum(purse.money, kept).ToString(System.Globalization.CultureInfo.InvariantCulture); }
    public static void M0018(int k) { var p = new Purse(); p.all[1] = p.money; p.money = decimal.One; p.all[2] = decimal.MinusOne; got = Sum(Sum(p.all[1], p.all[2]), p.money).ToString(System.Globalization.CultureInfo.InvariantCulture); }
    public static void M0019(int k) { var a = new Purse(); var b = new Purse { id = Guid.Empty, day = default }; if (k > 0) { b.id = a.id; b.day = a.day; } got = b.id + " " + b.day.Ticks; }
    public static void M0020(int k) { decimal? d = k > 1 ? purse.all[0] : (decimal?)null; got = d.HasValue ? "has" : "none"; }

    // one load after a choice between places: fields of several objects, or a field and a constant
    public class Names { public string a = "first", b = "second", c = null; public static string shared = "shared"; public int[] numbers = { 3, 1, 2 }; }
    static Names names = new Names();
    static string text = "text", none = null;
    static int calls;
    static string Next() { calls++; return "n" + calls; }
    public static void M0021(int k) { got = (k > 3 ? names.a : "literal") + (k < 1 ? text : "other"); }
    public static void M0022(int k) { string s; switch (k) { case 0: s = names.a; break; case 1: s = names.b; break; case 2: s = names.c; break; case 3: s = Names.shared; break; default: s = string.Empty; break; } got = s ?? "null"; }
    public static void M0023(int k) { var n = k > 2 ? names : null; got = n != null ? n.b : "nobody"; }
    public static void M0024(int k) { string s = k > 2 ? text : "before"; text = Next(); got = s + text; text = "text"; calls = 0; }
    public static void M0025(int k) { object a = k > 1 ? names : null, b = k > 4 ? text : null; if (a == null && b == null) got = "neither"; else if (a != null || b != null) got = "one"; }
    public static void M0026(int k) { var n = k > 2 ? names : null; string s = k > 1 ? n.a : "safe"; got = s; }
    // a struct inside a struct, neither with fields that can be named
    static DateTimeOffset stamp = new DateTimeOffset(2001, 2, 3, 4, 5, 6, TimeSpan.FromHours(2)), last;
    public static void M0027(int k) { DateTimeOffset d; if (k > 2) d = stamp; else d = default(DateTimeOffset); last = d; got = last.Ticks + " " + d.Offset.Ticks; }
    // an empty struct (size 1 in native code) passed, stored and returned
    public struct Unit { }
    public class UnitBox { public Unit u; public int n; }
    static Unit MakeUnit(int k) => default(Unit);
    static int ReadUnit(Unit u, int k) => k + 1;
    public static void M0028(int k) { var b = new UnitBox { u = MakeUnit(k), n = k }; b.u = default(Unit); got = ReadUnit(b.u, b.n).ToString(); }
    // choosing between an instance field and a static field address
    public class PairBox { public static string shared = "S"; public string own = "O"; public string Swap(bool flip) { string a = flip ? shared : own; string b = flip ? own : shared; return a + ":" + b; } }
    public static void M0029(int k) { got = new PairBox { own = "O" + k }.Swap(k > 2); }
    // a 4-byte struct chosen from two branches and passed on
    public struct Four { private byte b0, b1, b2, b3; public Four(byte a, byte b, byte c, byte d) { b0 = a; b1 = b; b2 = c; b3 = d; } public int Sum => b0 + b1 * 256 + b2 + b3; }
    static Four fA = new Four(1, 2, 3, 4), fB = new Four(5, 6, 7, 8);
    static int ReadFour(Four f) => f.Sum;
    public static void M0030(int k) { Four f = k > 2 ? fA : fB; got = ReadFour(f).ToString(); }
}
