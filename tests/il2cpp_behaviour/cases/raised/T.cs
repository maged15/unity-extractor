// Raising an object whose exception class is proven by checks on every way to the throw.
using System;
using System.Runtime.ExceptionServices;

public sealed class Holder
{
    private readonly ExceptionDispatchInfo info;
    public Holder(ExceptionDispatchInfo info) { this.info = info; }
    public ExceptionDispatchInfo Get() { return info; }
}

public class Plain
{
    public object error;
    public void Raise()
    {
        if (error is OperationCanceledException oce)
            throw oce;
        if (error is Holder h)
            h.Get().Throw();
        throw new InvalidOperationException();
    }
}

public class Box<U>
{
    public object error;
    public U value;
    public U Get()
    {
        if (error == null)
            return value;
        if (error is OperationCanceledException oce)
            throw oce;
        if (error is Holder h)
            h.Get().Throw();
        throw new InvalidOperationException();
    }
}

public struct Small
{
    public int x;
    public Small(int x) { this.x = x; }
}

public static class T
{
    public static string got;

    static ExceptionDispatchInfo Capture(string msg)
    {
        try { throw new ArgumentException(msg); }
        catch (Exception e) { return ExceptionDispatchInfo.Capture(e); }
    }

    static object MakeError(int k)
    {
        int r = k % 3;
        if (r == 0) return new OperationCanceledException("c" + k);
        if (r == 1) return new Holder(Capture("h" + k));
        return "other";
    }

    public static void M0000(int k)
    {
        var p = new Plain { error = MakeError(k) };
        try { p.Raise(); got = "ok"; }
        catch (OperationCanceledException e) { got = "cancel:" + e.Message; }
        catch (ArgumentException e) { got = "arg:" + e.Message; }
        catch (InvalidOperationException e) { got = "inv:" + e.Message; }
    }

    public static void M0001(int k)
    {
        var b = new Box<string> { value = "v" + k, error = k % 4 == 0 ? null : MakeError(k) };
        try { got = b.Get(); }
        catch (OperationCanceledException e) { got = "cancel:" + e.Message; }
        catch (ArgumentException e) { got = "arg:" + e.Message; }
        catch (InvalidOperationException e) { got = "inv:" + e.Message; }
    }

    public static void M0002(int k)
    {
        var b = new Box<Small> { value = new Small(k), error = k % 4 == 0 ? null : MakeError(k) };
        try { got = b.Get().x.ToString(); }
        catch (OperationCanceledException e) { got = "cancel:" + e.Message; }
        catch (ArgumentException e) { got = "arg:" + e.Message; }
        catch (InvalidOperationException e) { got = "inv:" + e.Message; }
    }
}
