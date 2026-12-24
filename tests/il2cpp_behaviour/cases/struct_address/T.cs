// A struct whose first field is an int is passed on by address: its address is not that of the field.
using System.Runtime.CompilerServices;

public struct S { public int a; public long b; public float c; public string s; public override string ToString() { return a + "/" + b + "/" + c + "/" + s; } }

public static class T
{
    public static string log;

    [MethodImpl(MethodImplOptions.NoInlining)] public static void Log(string s) { log += s + ";"; }
    public static void M0000(int k) { S v0 = new S { a = 1, s = "v" }; Log("" + v0); }
    public static void M0001(int k) { S v0 = new S { a = 1 }; Log("" + v0); }
    public static void M0002(int k) { S v0 = new S { a = k, b = 7 }; Log("" + v0); }
    public static void M0003(int k) { S v0 = new S { s = "v" }; Log("" + v0); }
    public static void M0004(int k) { S v0 = default(S); v0.a = 1; v0.s = "v"; Log("" + v0); }
    public static void M0005(int k) { S v0 = new S { a = 1, s = "v" }; Log(v0.a + "" + v0.s); }
    public static void M0006(int k) { S v0 = new S { a = 1, s = "v" }; v0.a += k; Log("" + v0); }
}
