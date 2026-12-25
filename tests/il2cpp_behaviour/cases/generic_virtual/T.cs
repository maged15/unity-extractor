// Generic methods that are virtual: which one runs is only known from the object, so the runtime is asked for it at each call.
using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;

public interface IReader { T Read<T>(string name); void Skip(); U Pair<T, U>(T a, U b); }

public abstract class Reader : IReader
{
    public string log = "";
    public abstract T Read<T>(string name);
    public virtual void Skip() { log += "s"; }
    public virtual U Pair<T, U>(T a, U b) { log += "p" + a + b; return b; }
    public virtual int Count<T>(T[] l) { return l.Length; }
}

public class Plain : Reader
{
    public override T Read<T>(string name) { log += "r" + name + typeof(T).Name; return default(T); }
    public override void Skip() { log += "S"; }
}

public class Boxed : Reader
{
    public object held;
    public override T Read<T>(string name) { log += "b" + name; return held is T ? (T)held : default(T); }
    public override U Pair<T, U>(T a, U b) { base.Pair(a, b); log += "P"; return default(U); }
    public override int Count<T>(T[] l) { return -l.Length; }
}

public class Of<V> : Reader
{
    public V v;
    public override T Read<T>(string name) { log += "o" + typeof(V).Name + typeof(T).Name; return v is T t ? t : default(T); }
    public int Both(Reader r) { return r.Read<V>("v") == null ? 1 : r.Count(new[] { v, v }); }
}

public static class T
{
    public static string log;
    public static object got;
    public static int count;
    public struct Two { public int a; public double b; public override string ToString() { return a + "/" + b; } }

    [MethodImpl(MethodImplOptions.NoInlining)] static Reader Make(int k)
    {
        switch (k & 3) { case 0: return new Plain(); case 1: return new Boxed { held = (k & 4) == 0 ? (object)k : "x" + k }; case 2: return new Of<string> { v = "v" + k }; default: return (k & 4) == 0 ? new Of<int> { v = k } : null; }
    }

    public static void M0000(int k) { var r = Make(k); got = r.Read<string>("a"); r.Skip(); log = r.log; }
    public static void M0001(int k) { var r = Make(k); count = r.Read<int>("b"); log = r.log; }
    public static void M0002(int k) { IReader r = Make(k); got = r.Read<string>("c"); count = r.Read<int>("d"); r.Skip(); log = ((Reader)r).log; }
    public static void M0003(int k) { var r = Make(k); got = r.Pair("q" + k, new Two { a = k, b = 0.5 }); log = r.log; }
    public static void M0004(int k) { IReader r = Make(k); got = r.Pair(k, k * 0.25f); log = ((Reader)r).log; }
    public static void M0005(int k) { var r = Make(k); count = r.Count(new string[k & 7]) + r.Count(new[] { 1.5, k }); got = r.Read<Two>("e"); log = r.log; }
    public static void M0006(int k) { var r = new Of<string> { v = "w" }; count = r.Both(Make(k)); log = r.log; }
    public static void M0007(int k) { count = 0; foreach (var r in new IReader[] { Make(k), Make(k + 1), Make(k + 2) }) if (r != null) { count += r.Read<int>("f") + r.Pair<int, int>(k, 3); r.Skip(); log = ((Reader)r).log; } }
}
