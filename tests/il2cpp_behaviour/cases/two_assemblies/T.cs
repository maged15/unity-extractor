public static class T
{
    public static long kept;
    public static int M0000(int k) { return Sums.Twice(k) + 1; }
    public static long M0001(int k) { long v = 5; Sums.Add(ref v, k); Sums.Add(ref kept, k); return v; }
    public static int M0002(int k) { int high, low; Sums.Split(k, out high, out low); return high * 100 + low; }
    public static float M0003(int k) { return Sums.Half(new Pair(k, 0.25f)); }
    public static double M0004(int k) { return Sums.Ratio(1, k); }
    public static int M0005(int k) { var c = new Counter(k); c.Step(3); c.Step(k); return c.count + Counter.made; }
    public static int M0006(int k) { return 100 / k; }
}
