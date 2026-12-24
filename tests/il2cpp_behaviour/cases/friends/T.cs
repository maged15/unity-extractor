public static class T
{
    public static int got;

    public static void M0000(int k) { var b = Box.Make(k); got = b.shown; }
    public static void M0001(int k) { var b = Box.Make(k); b.shown += 3; got = b.Twice(); }
    public static void M0002(int k) { var b = new Box(k); got = b.shown + Box.made; }
    public static void M0003(int k) { got = Box.Secret(k); }
    public static void M0004(int k) { var b = Box.Make(1); b.Peek = k; got = b.Peek + 1; }
    public static void M0005(int k) { Box.made = k; Box.Make(2); got = Box.made; }
    public static void M0006(int k) { var b = Box.Make(0); b.Hide(k); b.Hide(1); got = b.Hidden; }
    public static void M0007(int k) { var b = Box.Make(0); b.Hide(k); got = Box.Asked() * 1000 + b.Hidden; }
    public static void M0008(int k) { var p = new Point(k, 3); got = p.Sum; }
    public static void M0009(int k) { Store.Keep(new Point(k, k + 1)); got = Store.last.y + Store.total; }
    public static void M0010(int k) { Store.last.x = k; Store.last.y = 7; got = Store.last.Sum; }
    public static void M0011(int k) { var a = new Point[3]; a[1] = new Point(k, 2); a[2].y = k; got = a[1].Sum + a[2].Sum; }
}
