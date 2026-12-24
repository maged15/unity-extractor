public class Coarse : Gauge
{
    public Coarse(int level) : base(level) { }
    public override int Level { get { return (byte)base.Level + 1000; } }
}

public static class T
{
    public static long got;
    public static uint wide;

    static int V(int k) { return k * 131 - 1000; }

    public static void M0000(int k) { got = new Mask(V(k)).Low; }
    public static void M0001(int k) { got = new Mask(V(k) * 300).Short; }
    public static void M0002(int k) { wide = new Mask(V(k)).Unsigned; }
    public static void M0003(int k) { got = new Mask(V(k)).Wide; }
    public static void M0004(int k) { got = (sbyte)new Mask(V(k)); }
    public static void M0005(int k) { got = (ushort)new Mask(V(k) * 300); }
    public static int M0006(int k) { var m = new Mask(-1); m.AsByte = (byte)V(k); return m.Raw(); }
    public static int M0007(int k) { var m = new Mask(-1); m.AsShort = (short)(V(k) * 300); return m.Raw(); }
    public static int M0008(int k) { Gauge g = new Gauge(V(k) * 300); return g.Level; }
    public static int M0009(int k) { Gauge g = new Fine(V(k) * 300); return g.Level; }
    public static int M0010(int k) { Gauge g = new Coarse(V(k)); return g.Level; }
    public static int M0011(int k) { Gauge g = (k & 1) == 0 ? (Gauge)new Fine(V(k)) : new Coarse(V(k)); return g.Level; }
    public static void M0012(int k) { got = new Cell(V(k)).Low; }
    public static void M0013(int k) { var c = new Cell(-1); c.Half = (short)(V(k) * 300); got = c.Half * 100000L + c.Low; }
    public static int M0014(int k) { var m = new Mask(V(k)); int sum = 0; for (int i = 0; i < 3; i++) sum += m.Low + m.Short; return sum; }
    public static int M0015(int k) { var m = new Mask(V(k)); if (m.Low > 200) return 1; if (m.Short < 0) return 2; return 3; }
    public static void M0016(int k) { var m = new Mask(k); got = m.Low; wide = m.Unsigned; got = got * 1000 + m.Short; }
}
