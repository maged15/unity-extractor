// `run.py check` compiles this as it is and with CHANGED, and the second stands in for a badly recovered one.
// M0... must be reported as a difference, M8... as reaching a stub, M9... as the same.
using System;

public class Own : Exception { public int code; public Own(int code) : base("own") { this.code = code; } }
public struct S { public int a; public float f; }
public class Node { public Node next; public int v; }

public static class Counter<X> { public static int value; }

public static class T
{
#if CHANGED
    const int Other = 1;
#else
    const int Other = 0;
#endif
    public static int count;
    public static S kept;
    public static double zero;
    public static Node list;
    public static object[] pair;
    public static int[] big;
    public static class Inner { public static long n; }

    static float Nan(int payload) { return BitConverter.Int32BitsToSingle(0x7fc00000 | payload); }
    static void Change(ref S s) { s.a += Other; }
    static int Deep(int k) { return k < 0 ? 0 : Deep(k + 1) + 1; }

    public static int M0000(int k) { return k + Other; }
    public static void M0001(int k) { if (Other == 0) throw new InvalidOperationException("x"); throw new ArgumentException("x"); }
    public static void M0002(int k) { throw new InvalidOperationException("x" + Other); }
    public static void M0003(int k) { throw new Own(Other); }
    public static void M0004(int k) { count = Other; }
    public static void M0005(int k) { Inner.n = Other; }
    public static int M0006(int k) { var s = new S(); Change(ref s); return s.a; }
    public static void M0007(int k) { kept.a = Other; }
    public static float M0008(int k) { return Nan(Other); }
    public static void M0009(int k) { zero = Other == 0 ? 0.0 : -0.0; }
    public static S M0010(int k) { return new S { f = Other == 0 ? 0f : -0f }; }
    public static decimal M0011(int k) { return new decimal(0, 0, 0, Other != 0, 0); }
    public static int[,] M0012(int k) { return Other == 0 ? new int[2, 3] : new int[3, 2]; }
    public static void M0013(int k) { list = new Node { v = Other }; for (int i = 0; i < 100; i++) list = new Node { next = list }; }
    public static void M0014(int k) { var a = new Node(); pair = new object[] { a, Other == 0 ? a : new Node() }; }
    public static void M0015(int k) { while (Other != 0) count++; }
    public static int M0016(int k) { return Other == 0 ? 0 : Deep(k); }
    public static void M0017(int k) { if (Other != 0) Console.Error.Write("e"); }
    public static void M0018(int k) { if (k == -2147483648) count = Other; }
    public static void M0019(int k) { big = new int[200000]; big[199999] = Other; }
    static Array Grid(int row, int col) { return Array.CreateInstance(typeof(int), new[] { 2, 3 }, new[] { row, col }); }
    public static Array M0020(int k) { return Grid(Other, 0); }
    public static Array M0021(int k) { return Grid(0, -Other); }
    public static object M0022(int k) { try { return Grid(Other, 0).GetValue(0, 0); } catch (IndexOutOfRangeException) { return "outside"; } }
    public static Array M0023(int k) { return new int[2 + Other, 3 - Other]; }
    public static void M0024(int k) { Counter<int>.value = Other; }
    public static void M0025(int k) { Counter<Node[]>.value = Other; }
    public static int M8000(int k) { if (Other != 0) throw new NotImplementedException("Not recovered from Il2Cpp: made up"); return k; }
    public static int M8001(int k) { try { if (Other != 0) throw new NotImplementedException("Not recovered from Il2Cpp: made up"); } catch (Exception) { } return k; }
    public static float M9000(int k) { count = k; list = new Node { v = k }; return Nan(k & 7); }
    public static Array M9002(int k) { Counter<string>.value = k; return Grid(1, -1); }
    public static void M9001(int k) { throw new Own(k); }
}
