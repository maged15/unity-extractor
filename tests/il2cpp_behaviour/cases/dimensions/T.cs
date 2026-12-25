// Arrays of several dimensions: the runtime keeps their lengths apart and makes one place in memory out of the indices.
using System;

public struct Cell { public int a; public float b; public string c; }

public static class T
{
    public static int i;
    public static long l;
    public static double d;
    public static string s;
    static int[,] grid = Make(4, 5);
    static readonly float[,,] cube = new float[3, 4, 2];
    static Cell[,] cells = new Cell[3, 3];
    static object[,] things = new object[2, 6];

    static int[,] Make(int w, int h) { var g = new int[w, h]; for (int x = 0; x < w; x++) for (int y = 0; y < h; y++) g[x, y] = x * 10 + y; return g; }
    static int A(int k) => k % 7 - 1;

    public static void M0000(int k) { i = -1; i = grid[k % 5, k % 6]; }
    public static void M0001(int k) { i = -1; i = grid[A(k), 2]; }
    public static void M0002(int k) { i = -1; i = grid[2, A(k)]; }
    public static void M0003(int k) { var g = new int[3, 4]; g[k % 3, k % 5] = k; i = 0; foreach (int x in g) i = i * 3 + x; }
    public static void M0004(int k) { var g = Make(k % 4, k % 5); i = g.Length; l = g.GetLength(0) * 100 + g.GetLength(1) + g.Rank * 1000; }
    public static void M0005(int k) { var g = Make(4, 4); g[k % 4, 1] += k; g[1, k % 4]++; i = g[k % 4, 1] * 100 + g[1, k % 4]; }
    public static void M0006(int k) { cube[k % 3, k % 4, k % 3] = k * 0.5f; d = cube[k % 3, k % 4, k % 2] + cube[2, 3, 1]; }
    public static void M0007(int k) { int n = 0; for (int x = 0; x < grid.GetLength(0); x++) for (int y = 0; y < grid.GetLength(1); y++) n = n * 7 + grid[x, y] * k; i = n; }
    public static void M0008(int k) { cells[k % 3, 1].a = k; cells[k % 3, 1].b = k * 0.25f; cells[k % 3, 1].c = "c" + k; i = cells[k % 3, 1].a; d = cells[k % 3, 1].b; s = cells[k % 3, 1].c; }
    public static void M0009(int k) { var c = cells[k % 4, k % 3]; c.a++; cells[k % 3, k % 4] = c; i = cells[1, 1].a + c.a; }
    public static void M0010(int k) { things[k % 2, k % 7] = k; s = "" + things[1, k % 6] + things[0, 5]; }
    static void Up(ref int x, int n) { x += n; }
    public static void M0011(int k) { var g = Make(3, 3); Up(ref g[k % 3, k % 4], k); i = 0; foreach (int x in g) i = i * 5 + x; }
    public static void M0012(int k) { var g = new long[2, 3] { { 1, 2, 3 }, { 4, 5, 6 } }; l = g[k % 2, k % 3] * 1000 + g[1, 2 - k % 3]; }
    public static void M0013(int k) { var g = k % 5 == 0 ? null : grid; try { i = g[1, k % 9]; } catch (NullReferenceException) { i = -2; } catch (IndexOutOfRangeException) { i = -3; } }
    public static void M0014(int k) { var g = new byte[k % 4 + 1, 3, 2]; for (int x = 0; x <= k % 4; x++) for (int y = 0; y < 3; y++) g[x, y, 1] = (byte)(x * y + k); i = 0; foreach (byte x in g) i = i * 3 + x; }
    static U Pick<U>(U[,] g, int x, int y) => g[x, y];
    public static void M0015(int k) { i = Pick(grid, k % 4, k % 5); s = Pick(new[,] { { "a", "b" }, { "c", "d" } }, k % 2, k / 2 % 2); }
    public static void M0016(int k) { var g = new int[-(k % 3) + 1, 2]; i = g.Length; }
    public static void M0017(int k) { var g = Make(4, 4); int t = g[k % 4, 0]; g[k % 4, 0] = g[0, k % 4]; g[0, k % 4] = t; i = 0; foreach (int x in g) i = i * 3 + x; }
    public static void M0018(int k) { i = grid[k % 4 + (k & 1), k % 5 - (k & 1)] + grid.GetUpperBound(1); }
    public static void M0019(int k) { var g = new int[2][,] { Make(2, 2), Make(3, 1) }; i = -1; i = g[k % 2][k % 3, k % 2]; }
    public static void M0020(int k) { var g = Make(3, 3); int row = k % 5 == 0 ? 1 : (k & 1) + 1; g[row, 1] += k; i = 0; foreach (int x in g) i = i * 3 + x; }
}
