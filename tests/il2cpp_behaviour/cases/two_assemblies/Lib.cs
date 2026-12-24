// Public members only: recovered or original, this assembly must serve the recovered game alike.
using System.Runtime.CompilerServices;

public struct Pair
{
    public int x;
    public float y;
    public Pair(int x, float y) { this.x = x; this.y = y; }
}

public class Counter
{
    public int count;
    public static int made;
    public Counter(int start) { count = start; made++; }
    [MethodImpl(MethodImplOptions.NoInlining)] public void Step(int by) { count += by; }
}

public static class Sums
{
    public static long total;
    [MethodImpl(MethodImplOptions.NoInlining)] public static int Twice(int x) { return x * 2; }
    [MethodImpl(MethodImplOptions.NoInlining)] public static void Add(ref long to, int x) { to += x; total += x; }
    [MethodImpl(MethodImplOptions.NoInlining)] public static void Split(int x, out int high, out int low) { high = x / 10; low = x % 10; }
    [MethodImpl(MethodImplOptions.NoInlining)] public static float Half(Pair p) { return p.x * 0.5f + p.y; }
    [MethodImpl(MethodImplOptions.NoInlining)] public static double Ratio(int a, int b) { return (double)a / b; }
}
