public class Holder { public Tint tint; }

public static class T
{
    static readonly Tint Grey = new Tint(0x017E7F80);
    static readonly Tint Whole = new Tint(-2);
    public static Tint last;
    public static long got;

    public static void M0000(int k) { got = Tint.Red.r + Tint.Red.a * 1000 + Tint.Red.g; }
    public static void M0001(int k) { got = Tint.Red.Packed; }
    public static void M0002(int k) { got = Tint.Mixed.r + 1000 * Tint.Mixed.g + 1000000 * Tint.Mixed.b + 1000000000L * Tint.Mixed.a; }
    public static void M0003(int k) { got = Grey.Packed; }
    public static void M0004(int k) { got = Whole.r + Whole.a * 256; }
    public static void M0005(int k) { var t = Grey; t.g = (byte)k; got = t.Packed; last = Grey; }
    public static void M0006(int k) { var t = Tint.Red; t.Packed = k; got = t.r + t.g * 1000 + t.b * 1000000L + t.a * 1000000000L; }
    public static void M0007(int k) { last = new Tint(k); last.a = 9; got = last.Packed; }
    public static void M0008(int k) { last = Grey; last.r = (byte)(k * 3); }
    public static void M0009(int k) { var h = new Holder { tint = Tint.Mixed }; h.tint.b = (byte)k; got = h.tint.Packed; }
    public static void M0010(int k) { var all = new Tint[3]; all[1] = Grey; all[1].a = (byte)k; all[2].Packed = k; got = all[1].Packed * 3L + all[2].r + all[0].Packed; }
    public static void M0011(int k) { last = (k & 1) == 0 ? Tint.Red : Tint.Mixed; got = last.Packed; }
    public static Tint M0012(int k) { return k > 0 ? Grey : Whole; }
    public static void M0014(int k) { var t = new Tint((byte)k, 127, 126, 1); got = t.Packed; last = t; }
    static void Paint(ref Tint t, int k) { t.r = (byte)k; t.Packed ^= 0x01000100; }
    public static void M0013(int k) { var t = Grey; Paint(ref t, k); last = t; got = Grey.Packed; }

    // one of two structs, one of them static with a larger static struct of the same shape before it
    public struct Many { public int f; public string s; public int hid; }
    public struct Trio<X> { public X f; public string s; public int n; public string Show() => f + "," + s + "," + n; }
    public static Trio<Many> before;
    public static Trio<string> first;
    public static Trio<string>[] rest = new Trio<string>[2];
    public static string pick;

    public static void M0090(int k)
    {
        before.s = "wrong"; before.f.s = "also wrong"; first.f = "f" + k; first.s = "s"; first.n = k; rest[1].f = "r"; rest[1].s = "t"; rest[1].n = 5;
        Trio<string> one = k < 9 ? first : rest[1];
        one.s = "new" + one.n;
        pick = one.Show();
    }

    // loops whose condition asks for a class that may not be ready yet: compilers turn them round and enter them at two places
    public static void M0091(int k) { long n = 0; for (int i = 1; i < Shelf.rows.Length; i++) { Shelf.Touch(i + k); n += Shelf.rows[i] * i; } got = n + Shelf.touched; }
    public static void M0092(int k) { long n = 0; int i = k & 3; while (Late.limit > i) { n = n * 7 + Late.Step(ref i); if (n > 100000) n -= Late.limit; } got = n * 100 + i; }
    public static void M0093(int k) { long n = 0; for (int i = 0; i < Shelf.rows.Length; i++) for (int j = i; j < Late.limit; j++) { if (((i ^ j ^ k) & 3) == 0) continue; n += Shelf.rows[i] + j * Late.weight; Shelf.Touch(j); } got = n; }
}

public static class Shelf
{
    public static int[] rows = { 3, 1, 4, 1, 5, 9 };
    public static int touched;
    static Shelf() { touched = 2; }
    public static void Touch(int n) { touched = touched * 3 % 1009 + n; }
}

public static class Late
{
    public static int limit = 9, weight = 11;
    static Late() { weight = 13; }
    public static int Step(ref int i) { i += 2; return i * weight; }
}
