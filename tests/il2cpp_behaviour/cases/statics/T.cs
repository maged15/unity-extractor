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
}
