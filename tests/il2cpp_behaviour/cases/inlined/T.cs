// Methods asked to be inlined: Il2Cpp puts a copy into every file that calls them, and the C++ compiler may leave the copy a
// function of its own. It is in no table of the game, and it begins with looking up what it refers to, like a helper of the runtime.
using System;
using System.Runtime.CompilerServices;

public class Held { public int a, b, c; public float x, y, z; public string s; public int[] row = new int[4]; }
public struct V3 { public float x, y, z; public V3(float a, float b, float c) { x = a; y = b; z = c; } }

public static class Lazy
{
    public static int count = 3; public static float scale = 1.5f; public static string name = "n";
    static Lazy() { count = 4; }

    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static void Put(Held h, int v) { h.a = v + count; h.b = v * count; h.c = h.a ^ h.b; count++; }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static void Move(Held h, float v) { h.x += v * scale; h.y += v / scale; h.z = h.x * h.y - scale; }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static float Length(ref V3 v) { return (float)Math.Sqrt(v.x * v.x + v.y * v.y + v.z * v.z) * scale; }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static void Name(Held h, string s) { h.s = s + name; h.row[count & 3] = count; }
    // large enough, and called often enough, to stay a function of its own
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static void Mix(Held h, int v)
    {
        h.a = h.a * 31 + v + Other.seed; h.b ^= h.a * 17 + (h.b >> 3); h.c += h.a % 7 * (h.b & 15) - v; h.x = h.x * 0.5f + h.a % 100; h.y = h.y * 0.25f - h.b % 50; h.z += h.x * h.y * 0.01f;
        h.a -= h.c * 3; h.b += h.c ^ v * 5; h.c = (h.c << 2) - h.a % 11; h.x -= h.z * 0.125f; h.y += h.x * 0.75f; h.z = h.z * 0.5f + h.c % 9;
        Other.seed = Other.seed * 5 + 1 + (h.a & 3);
    }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static int Sum(Held h) { int n = 0; for (int i = 0; i < h.row.Length; i++) n += h.row[i] * count; return n; }
}

public class Other { public static int seed = 11; }

public static class T
{
    public static string log = "";
    static void Say(string s) { log += s + ";"; }
    static void Show(Held h) { Say(h.a + "," + h.b + "," + h.c + "," + h.x + "," + h.y + "," + h.z + "," + h.s); }

    public static void M0001(int k) { log = ""; Lazy.count = 4; var h = new Held(); Lazy.Put(h, k); Show(h); Lazy.Put(h, k + 1); Lazy.Put(h, h.c); Show(h); }
    public static void M0002(int k) { log = ""; Lazy.count = 4; var h = new Held(); Lazy.Put(h, k * 3); Lazy.Put(h, 7); Say("" + Lazy.count); Show(h); }
    public static void M0003(int k) { log = ""; var h = new Held(); Lazy.Move(h, k); Lazy.Move(h, 0.5f); Show(h); Lazy.Move(h, h.z); Show(h); }
    public static void M0004(int k) { log = ""; var v = new V3(k, k + 1, 2); Say("" + Lazy.Length(ref v)); v.x = 3; Say("" + Lazy.Length(ref v)); }
    public static void M0005(int k) { log = ""; Lazy.count = k & 7; var h = new Held(); Lazy.Name(h, "a" + k); Show(h); Lazy.Name(h, h.s); Show(h); Say("" + Lazy.Sum(h) + h.row[Lazy.count & 3]); }
    public static void M0006(int k) { log = ""; Lazy.count = 4; var h = new Held(); for (int i = 0; i < (k & 3) + 1; i++) { Lazy.Put(h, i); Lazy.Move(h, i); } Say("" + Lazy.Sum(h)); Show(h); }
    public static void M0007(int k) { log = ""; Other.seed = 11; var h = new Held(); Lazy.Mix(h, k); Lazy.Mix(h, 1); Show(h); Lazy.Mix(h, h.a & 31); Lazy.Mix(h, k * 2); Lazy.Mix(h, 5); Show(h); Say("" + Other.seed); }
    public static void M0008(int k) { log = ""; Other.seed = k; var h = new Held(); for (int i = 0; i < 3; i++) { Lazy.Mix(h, i); Lazy.Mix(h, k - i); } Show(h); Lazy.Mix(h, Other.seed); Lazy.Mix(h, 2); Show(h); }
}
