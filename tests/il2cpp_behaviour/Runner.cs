// compare ORIGINALS DLL LIBDIR FROM INPUTS : runs every T.M<number>(int) of the original and of the recovered assembly
// digest DLL : one line per method with a body: its name, then a hash of its code, or STUB and why
using System; using System.Collections; using System.Collections.Generic; using System.Collections.Immutable; using System.IO; using System.Linq;
using System.Reflection; using System.Reflection.Emit; using System.Reflection.Metadata; using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable; using System.Runtime.CompilerServices; using System.Runtime.Loader; using System.Security.Cryptography;
using System.Text; using System.Text.RegularExpressions; using System.Threading;

class Side : AssemblyLoadContext
{
    readonly string dir;
    public Side(string dir) : base(true) { this.dir = dir; }
    protected override Assembly Load(AssemblyName n)
    {
        var p = Path.Combine(dir, n.Name + ".dll");
        return File.Exists(p) ? LoadFromAssemblyPath(p) : null;
    }
}

static class Compare
{
    const BindingFlags Statics = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;
    [ThreadStatic] static bool stubbed, cut;

    // Every value with its type, so that a boxed int and a boxed long differ; references are numbered, so that shared objects show
    static void Show(StringBuilder s, object o, Dictionary<object, int> seen, int depth)
    {
        if (s.Length > 4000000 || depth > 500) { cut = true; return; }   // what is left out cannot be called equal
        if (o == null) { s.Append("null"); return; }
        var t = o.GetType();
        s.Append(t).Append(':');
        if (o is float f) s.Append(BitConverter.SingleToInt32Bits(f).ToString("x8"));
        else if (o is double d) s.Append(BitConverter.DoubleToInt64Bits(d).ToString("x16"));
        else if (o is decimal m) s.Append(string.Join(",", decimal.GetBits(m)));   // -0 and the scale
        else if (o is string || o is StringBuilder || o is Type || t.IsPrimitive) s.Append(Regex.Escape(Convert.ToString(o, System.Globalization.CultureInfo.InvariantCulture)));
        else if (t.IsEnum) s.Append(Convert.ChangeType(o, Enum.GetUnderlyingType(t)));
        else
        {
            if (!t.IsValueType) { if (seen.TryGetValue(o, out var at)) { s.Append('@').Append(at); return; } seen[o] = seen.Count; }
            if (o is Array grid) for (int i = 0; i < grid.Rank; i++) s.Append('[').Append(grid.GetLowerBound(i)).Append(',').Append(grid.GetLength(i)).Append(']');
            if (o is Delegate g) foreach (var one in g.GetInvocationList()) { s.Append(one.Method.DeclaringType).Append('.').Append(one.Method.Name).Append(' '); Show(s, one.Target, seen, depth + 1); }
            else if (o is IEnumerable all && (o is Array || t.Namespace?.StartsWith("System") == true)) { s.Append('['); foreach (var x in all) { Show(s, x, seen, depth + 1); s.Append(','); } s.Append(']'); }
            else Fields(s, o, seen, depth, _ => true);
        }
    }

    static void Fields(StringBuilder s, object o, Dictionary<object, int> seen, int depth, Func<Type, bool> of)
    {
        s.Append('{');
        for (var b = o.GetType(); b != null && b != typeof(object); b = b.BaseType)
            if (of(b))
                foreach (var q in b.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly).OrderBy(q => q.Name, StringComparer.Ordinal))
                    if (!q.FieldType.IsPointer) { s.Append(q.Name).Append('='); Show(s, q.GetValue(o), seen, depth + 1); s.Append(' '); }
        s.Append('}');
    }

    // With the fields the case's own exception types declare: the message alone does not tell two of them apart
    static string Thrown(Exception e)
    {
        var s = new StringBuilder("threw");
        for (; e != null; e = e.InnerException)
        {
            s.Append(' ').Append(e.GetType().FullName).Append(": ").Append(Regex.Escape(e.Message));
            Fields(s, e, new Dictionary<object, int>(ReferenceEqualityComparer.Instance), 0, t => t.Assembly != typeof(object).Assembly);
        }
        return s.ToString();
    }

    // Closed generic types that an assembly names, such as Counter<int>: each has static fields of its own.
    // Those that only come about inside other generic code are not found: a case has to show them itself.
    static IEnumerable<Type> Closed(Assembly a)
    {
        for (int i = 1; ; i++)
        {
            Type t;
            try { t = a.ManifestModule.ResolveType(0x1B000000 | i); }
            catch (ArgumentOutOfRangeException) { yield break; }
            catch (Exception) { continue; }                                    // it stands for a parameter
            while (t.HasElementType) t = t.GetElementType();
            if (t.IsConstructedGenericType && !t.ContainsGenericParameters) yield return t;
        }
    }

    // The type of the same name in other files; what the runtime brings is the same for both sides
    static Type Same(Type t, List<Assembly> files, HashSet<Assembly> mine)
    {
        if (t.IsConstructedGenericType)
        {
            var d = Same(t.GetGenericTypeDefinition(), files, mine); var args = t.GetGenericArguments().Select(x => Same(x, files, mine)).ToArray();
            return d == null || args.Contains(null) ? null : d.MakeGenericType(args);
        }
        if (t.IsArray) { var e = Same(t.GetElementType(), files, mine); return e == null ? null : t.IsSZArray ? e.MakeArrayType() : e.MakeArrayType(t.GetArrayRank()); }
        return mine.Contains(t.Assembly) ? files.Select(a => a.GetType(t.FullName)).FirstOrDefault(x => x != null) : t;
    }

    const string TooMuch = "too much to compare: ", Hung = "did not return";

    // One call in a fresh load of the assemblies: what it returned or threw, what it printed, and every static field afterwards
    static (string, bool) Call(string dll, string dir, Type[] types, HashSet<Assembly> mine, string name, int k)
    {
        var side = new Side(dir); var s = new StringBuilder(); var print = new StringWriter(); var stub = false;
        var thread = new Thread(() =>
        {
            stubbed = cut = false;
            Console.SetOut(print); Console.SetError(print);
            var seen = new Dictionary<object, int>(ReferenceEqualityComparer.Instance);
            var files = new List<Assembly>();
            try
            {
                files.Add(side.LoadFromAssemblyPath(dll));
                var lib = Path.Combine(dir, "Lib.dll");
                if (File.Exists(lib)) files.Add(side.LoadFromAssemblyPath(lib));
                var m = files[0].GetType("T").GetMethod(name, Statics, new[] { typeof(int) });
                var r = m.Invoke(null, BindingFlags.DoNotWrapExceptions, null, new object[] { k }, null);
                if (m.ReturnType == typeof(void)) s.Append("void"); else Show(s, r, seen, 0);
            }
            catch (Exception e) { s.Append(Thrown(e)); }
            s.Append(" | printed ").Append(Regex.Escape(print.ToString()));
            foreach (var type in types)
                try
                {
                    var t = Same(type, files, mine);
                    if (t == null) { s.Append(" | no type ").Append(type); continue; }
                    foreach (var q in t.GetFields(Statics).Where(q => !q.IsLiteral).OrderBy(q => q.Name, StringComparer.Ordinal))
                    {
                        s.Append(" | ").Append(type).Append('.').Append(q.Name).Append('=');
                        Show(s, q.GetValue(null), seen, 0);
                    }
                }
                catch (Exception e) { s.Append(" | ").Append(type).Append(' ').Append(Thrown(e)); }
            stub = stubbed;
            if (cut) s.Insert(0, TooMuch);
        }, 8 << 20) { IsBackground = true };
        thread.Start();
        var done = thread.Join(4000);
        if (done) side.Unload();
        return done ? (s.ToString(), stub) : (Hung, false);
    }

    public static int Run(string originals, string dll, string libs, int from, int[] inputs)
    {
        var o = Console.Out;
        AppDomain.CurrentDomain.FirstChanceException += (_, e) =>
        {
            if (e.Exception is NotImplementedException && e.Exception.Message.StartsWith("Not recovered from Il2Cpp")) stubbed = true;
        };
        var first = new Side(originals);
        var mine = Directory.GetFiles(originals, "*.dll").Select(first.LoadFromAssemblyPath).ToArray();
        var types = mine.SelectMany(a => a.GetTypes()).Where(t => !t.ContainsGenericParameters && !t.FullName.Contains('<'))
            .Concat(mine.SelectMany(Closed).Distinct().Where(t => mine.Contains(t.Assembly) && !t.ToString().Contains('<'))).OrderBy(t => t.ToString(), StringComparer.Ordinal).ToArray();
        var known = mine.ToHashSet();
        var main = Path.Combine(originals, "Assembly-CSharp.dll");
        var entries = mine.Select(a => a.GetType("T")).First(t => t != null).GetMethods(Statics)
            .Where(m => Regex.IsMatch(m.Name, @"^M\d+$") && m.GetParameters().Select(p => p.ParameterType).SequenceEqual(new[] { typeof(int) }))
            .Select(m => m.Name).OrderBy(n => n, StringComparer.Ordinal).ToArray();
        var odd = mine.Select(a => a.GetType("T")).First(t => t != null).GetMethods(Statics | BindingFlags.Instance)
            .Where(m => Regex.IsMatch(m.Name, @"^M\d+$") && !entries.Contains(m.Name)).Select(m => m.Name).ToArray();
        if (odd.Length > 0) { Console.Error.WriteLine("never called, an entry is `static M<number>(int)`: " + string.Join(" ", odd)); return 2; }
        var stderr = Console.Error;
        for (int i = from; i < entries.Length; i++)
        {
            var name = entries[i]; string differ = null; var stub = false; var hung = false;
            o.WriteLine($"AT {i} {name}"); o.Flush();
            foreach (var k in inputs)
            {
                o.WriteLine($"IN original k={k}"); o.Flush();
                var (want, _) = Call(main, originals, types, known, name, k);
                o.WriteLine($"IN recovered k={k}"); o.Flush();
                var (got, reached) = Call(dll, libs, types, known, name, k);
                hung = want == Hung || got == Hung;
                if (reached) stub = true;
                else if (got != want || hung || want.StartsWith(TooMuch))
                {
                    int at = 0; while (at < want.Length && at < got.Length && want[at] == got[at]) at++;
                    int lo = Math.Max(0, at - 60);
                    string Cut(string x) => x.Substring(lo, Math.Min(200, x.Length - lo));
                    differ = $"k={k}\t{Cut(want)}\t{Cut(got)}";
                }
                if (differ != null || hung) break;
            }
            o.WriteLine(differ != null ? $"DIFF {name}\t{differ}" : stub ? $"STUB {name}" : $"SAME {name}"); o.Flush();
            // a call that hangs runs on: it would take time and print into the next one's output, so start a new process
            if (hung) { o.WriteLine($"NEXT {i + 1}"); o.Flush(); Console.SetError(stderr); return 3; }
        }
        o.WriteLine($"END {entries.Length}");
        return 0;
    }
}

// Metadata only, nothing is loaded or run: tokens become names, so that two builds of a DLL can be compared
class Digest : ISignatureTypeProvider<string, object>
{
    readonly MetadataReader r;
    readonly Dictionary<int, string> names = new();
    static readonly Dictionary<short, OpCode> Ops = typeof(OpCodes).GetFields().Select(f => (OpCode)f.GetValue(null)).ToDictionary(c => c.Value);
    Digest(MetadataReader r) { this.r = r; }

    public string GetPrimitiveType(PrimitiveTypeCode c) => c.ToString();
    public string GetSZArrayType(string t) => t + "[]";
    public string GetArrayType(string t, ArrayShape s) => t + "[" + new string(',', s.Rank - 1) + "]";
    public string GetByReferenceType(string t) => t + "&";
    public string GetPointerType(string t) => t + "*";
    public string GetPinnedType(string t) => "pinned " + t;
    public string GetModifiedType(string m, string t, bool required) => t + (required ? " modreq " : " modopt ") + m;
    public string GetGenericInstantiation(string t, ImmutableArray<string> a) => t + "<" + string.Join(",", a) + ">";
    public string GetGenericTypeParameter(object c, int i) => "!" + i;
    public string GetGenericMethodParameter(object c, int i) => "!!" + i;
    public string GetFunctionPointerType(MethodSignature<string> s) => "fn " + Sig(s);
    public string GetTypeFromDefinition(MetadataReader _, TypeDefinitionHandle h, byte kind) => Name(MetadataTokens.GetToken(h));
    public string GetTypeFromReference(MetadataReader _, TypeReferenceHandle h, byte kind) => Name(MetadataTokens.GetToken(h));
    public string GetTypeFromSpecification(MetadataReader _, object c, TypeSpecificationHandle h, byte kind) => Name(MetadataTokens.GetToken(h));
    string Sig(MethodSignature<string> s) => $"{(s.Header.IsInstance ? "instance " : "")}{s.ReturnType}({string.Join(",", s.ParameterTypes)})";

    string Name(int token)
    {
        if (!names.TryGetValue(token, out var n)) names[token] = n = Resolve(MetadataTokens.EntityHandle(token));
        return n;
    }
    string Dot(StringHandle space) => space.IsNil || r.GetString(space) == "" ? "" : r.GetString(space) + ".";
    string Of(EntityHandle h) => Name(MetadataTokens.GetToken(h));
    string Resolve(EntityHandle h)
    {
        switch (h.Kind)
        {
            case HandleKind.TypeDefinition:
                var t = r.GetTypeDefinition((TypeDefinitionHandle)h);
                return (t.GetDeclaringType().IsNil ? Dot(t.Namespace) : Of(t.GetDeclaringType()) + "/") + r.GetString(t.Name);
            case HandleKind.TypeReference:
                var q = r.GetTypeReference((TypeReferenceHandle)h);
                var scope = q.ResolutionScope.Kind == HandleKind.TypeReference ? Of(q.ResolutionScope) + "/"
                    : (q.ResolutionScope.Kind == HandleKind.AssemblyReference ? "[" + r.GetString(r.GetAssemblyReference((AssemblyReferenceHandle)q.ResolutionScope).Name) + "]" : "") + Dot(q.Namespace);
                return scope + r.GetString(q.Name);
            case HandleKind.TypeSpecification:
                return r.GetTypeSpecification((TypeSpecificationHandle)h).DecodeSignature(this, null);
            case HandleKind.FieldDefinition:
                var f = r.GetFieldDefinition((FieldDefinitionHandle)h);
                return f.DecodeSignature(this, null) + " " + Of(f.GetDeclaringType()) + "::" + r.GetString(f.Name);
            case HandleKind.MethodDefinition:
                var m = r.GetMethodDefinition((MethodDefinitionHandle)h);
                return Of(m.GetDeclaringType()) + "::" + r.GetString(m.Name) + "`" + m.GetGenericParameters().Count + " " + Sig(m.DecodeSignature(this, null));
            case HandleKind.MemberReference:
                var x = r.GetMemberReference((MemberReferenceHandle)h);
                var of = x.Parent.Kind == HandleKind.ModuleReference ? "" : Of(x.Parent);
                return of + "::" + r.GetString(x.Name) + " " + (x.GetKind() == MemberReferenceKind.Field ? x.DecodeFieldSignature(this, null) : Sig(x.DecodeMethodSignature(this, null)));
            case HandleKind.MethodSpecification:
                var p = r.GetMethodSpecification((MethodSpecificationHandle)h);
                return Of(p.Method) + "<" + string.Join(",", p.DecodeSignature(this, null)) + ">";
            case HandleKind.StandaloneSignature:
                return "calli " + Sig(r.GetStandaloneSignature((StandaloneSignatureHandle)h).DecodeMethodSignature(this, null));
        }
        return h.Kind.ToString();
    }

    string Code(MethodBodyBlock body, out string stub)
    {
        var s = new StringBuilder(); var il = body.GetILReader(); var ops = new List<(OpCode, string)>();
        if (!body.LocalSignature.IsNil)
            s.Append(body.LocalVariablesInitialized ? "init " : "").AppendJoin(",", r.GetStandaloneSignature(body.LocalSignature).DecodeLocalSignature(this, null)).Append('\n');
        while (il.RemainingBytes > 0)
        {
            var at = il.Offset; int b = il.ReadByte();
            var op = Ops[unchecked((short)(b == 0xfe ? 0xfe00 | il.ReadByte() : b))];
            string x = op.OperandType switch
            {
                OperandType.InlineNone => "",
                OperandType.ShortInlineBrTarget => (il.ReadSByte() + il.Offset).ToString(),
                OperandType.InlineBrTarget => (il.ReadInt32() + il.Offset).ToString(),
                OperandType.ShortInlineI or OperandType.ShortInlineVar => il.ReadByte().ToString(),
                OperandType.InlineVar => il.ReadUInt16().ToString(),
                OperandType.InlineI or OperandType.ShortInlineR => il.ReadInt32().ToString("x"),
                OperandType.InlineI8 or OperandType.InlineR => il.ReadInt64().ToString("x"),
                OperandType.InlineString => r.GetUserString(MetadataTokens.UserStringHandle(il.ReadInt32() & 0xffffff)),
                OperandType.InlineSwitch => Switch(ref il),
                _ => Name(il.ReadInt32()),
            };
            ops.Add((op, x));
            s.Append(at).Append(' ').Append(op.Name).Append(' ').Append(x).Append('\n');
        }
        foreach (var e in body.ExceptionRegions)
            s.Append($"{e.Kind} {e.TryOffset} {e.TryLength} {e.HandlerOffset} {e.HandlerLength} {e.FilterOffset} {(e.CatchType.IsNil ? "" : Of(e.CatchType))}\n");
        stub = ops.Count == 3 && ops[0].Item1 == OpCodes.Ldstr && ops[0].Item2.StartsWith("Not recovered from Il2Cpp") && ops[1].Item2.Contains("NotImplementedException") && ops[2].Item1 == OpCodes.Throw
            ? Regex.Replace(ops[0].Item2, @"[\t\r\n]", " ") : null;
        return s.ToString();
    }
    static string Switch(ref BlobReader il)
    {
        var rel = new int[il.ReadInt32()];
        for (int i = 0; i < rel.Length; i++) rel[i] = il.ReadInt32();
        var end = il.Offset;
        return string.Join(",", rel.Select(x => x + end));
    }

    public static int Run(string dll)
    {
        using var pe = new PEReader(File.OpenRead(dll));
        var d = new Digest(pe.GetMetadataReader()); var seen = new Dictionary<string, int>();
        using var o = new StreamWriter(Console.OpenStandardOutput());
        foreach (var h in d.r.MethodDefinitions)
        {
            var m = d.r.GetMethodDefinition(h);
            if (m.RelativeVirtualAddress == 0 || (m.ImplAttributes & MethodImplAttributes.CodeTypeMask) != MethodImplAttributes.IL) continue;
            var name = Regex.Replace(d.Of(h), @"[\t\r\n]", " ");
            seen[name] = seen.GetValueOrDefault(name) + 1;
            if (seen[name] > 1) name += " #" + seen[name];
            var code = d.Code(pe.GetMethodBody(m.RelativeVirtualAddress), out var stub);
            o.WriteLine(name + "\t" + (stub != null ? "STUB " + stub.Split(": ", 2)[^1] : Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(code)), 0, 12)));
        }
        return 0;
    }
}

static class Program
{
    static int Main(string[] a) => a[0] == "digest" ? Digest.Run(a[1])
        : Compare.Run(Path.GetFullPath(a[1]), Path.GetFullPath(a[2]), Path.GetFullPath(a[3]), int.Parse(a[4]), a[5].Split(',').Select(int.Parse).ToArray());
}
