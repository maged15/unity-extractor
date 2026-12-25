// Copies across register and stack boundaries. Both members of the pair must survive.
using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;

public struct Row
{
    public long a;
    public int b;
}

public struct Duo<U>
{
    public U first, second;
}

public class Shelf<A, B>
{
    public KeyValuePair<A, B> entry;

    [MethodImpl(MethodImplOptions.NoInlining)]
    public KeyValuePair<A, B> Get() { return entry; }

    [MethodImpl(MethodImplOptions.NoInlining)]
    public object Box() { return entry; }

    [MethodImpl(MethodImplOptions.NoInlining)]
    public void Put(KeyValuePair<A, B> value) { entry = value; }
}

public static class T
{
    public static string got;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static U Take<U>(Duo<U> pair, out U other)
    {
        other = pair.second;
        return pair.first;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Find<U>(U[] values, Predicate<U> matches)
    {
        for (int i = 0; i < values.Length; i++)
            if (matches(values[i])) return i;
        return -1;
    }

    public static void M0000(int k)
    {
        var shelf = new Shelf<string, Row>();
        shelf.Put(new KeyValuePair<string, Row>("key" + k, new Row { a = (long)k * 9000000001, b = k + 5 }));
        var p = shelf.Get();
        var q = (KeyValuePair<string, Row>)shelf.Box();
        got = p.Key + ":" + p.Value.a + ":" + q.Key + ":" + q.Value.b;
    }

    public static void M0001(int k)
    {
        var pair = new Duo<Row> { first = new Row { a = k, b = 8 }, second = new Row { a = -k, b = k } };
        var row = Take(pair, out var other);
        got = row.a + ":" + row.b + ":" + other.a + ":" + other.b;
    }

    static bool Match(Duo<Row> x) { return x.first.b == x.second.a; }

    public static void M0002(int k)
    {
        var a = new Duo<Row>[3];
        a[0].first.b = a[1].first.b = a[2].first.b = k;
        a[1].second.a = 1;
        a[2].second.a = 2;
        got = Find(a, Match).ToString();
    }
}
