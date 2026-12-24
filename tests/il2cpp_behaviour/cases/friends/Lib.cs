// Internal members that T may name, and private ones that only the inlined public methods touch.
using System.Runtime.CompilerServices;

[assembly: InternalsVisibleTo("Assembly-CSharp")]

public class Box
{
    internal int shown;
    internal static int made;
    private int hidden;
    private static int asked;
    internal Box(int start) { shown = start; made++; }
    public static Box Make(int start) { return new Box(start); }
    internal int Twice() { return shown * 2; }
    [MethodImpl(MethodImplOptions.NoInlining)] internal static int Secret(int x) { return x ^ 0x55; }
    internal int Peek { get; set; }
    public int Hidden { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return hidden; } }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public void Hide(int x) { hidden += x; asked++; }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static int Asked() { return asked; }
}

internal struct Point
{
    internal int x;
    internal int y;
    internal Point(int x, int y) { this.x = x; this.y = y; }
    internal int Sum { get { return x + y; } }
}

internal static class Store
{
    internal static Point last;
    internal static int total;
    [MethodImpl(MethodImplOptions.NoInlining)] internal static void Keep(Point p) { last = p; total += p.x; }
}
