// Jit.exe DIR FROM OUT DLL...: has Mono compile every method (nothing is run). Writes the number it is at first, so that a crash shows which method it was.
using System; using System.IO; using System.Linq; using System.Reflection; using System.Runtime.CompilerServices;
static class Jit {
  static void Main(string[] a) {
    string dir = a[0]; int from = int.Parse(a[1]), n = 0;
    AppDomain.CurrentDomain.AssemblyResolve += (s, e) => { var p = Path.Combine(dir, new AssemblyName(e.Name).Name + ".dll"); return File.Exists(p) ? Assembly.LoadFrom(p) : null; };
    var w = new StreamWriter(a[2], true) { AutoFlush = true };
    var at = new FileStream(a[2] + ".at", FileMode.Create);
    const BindingFlags F = BindingFlags.Static | BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;
    foreach (var d in a.Skip(3)) {
      Type[] ts; var asm = Assembly.LoadFrom(Path.Combine(dir, d));
      try { ts = asm.GetTypes(); } catch (ReflectionTypeLoadException e) { ts = e.Types.Where(x => x != null).ToArray(); if (from == 0) foreach (var m in e.LoaderExceptions.Select(x => x.Message).Distinct().Take(20)) w.WriteLine("TYPE\t" + d + "\t" + m.Replace("\n", " ")); }
      foreach (var t0 in ts) {
        MethodBase[] ms = null; Type t = t0;
        try {
          if (t.IsGenericTypeDefinition) { try { t = t.MakeGenericType(t.GetGenericArguments().Select(x => typeof(object)).ToArray()); } catch (Exception) { t = null; } }
          if (t != null) ms = t.GetMethods(F).Cast<MethodBase>().Concat(t.GetConstructors(F)).OrderBy(x => x.MetadataToken).ToArray();
        } catch (Exception e) { while (e.InnerException != null) e = e.InnerException; if (n >= from) w.WriteLine("LOAD\t" + d + "\t" + t0 + "\t" + e.GetType().Name + " " + e.Message.Replace("\n", " ")); }
        if (ms == null) continue;
        foreach (var m0 in ms) {
          n++; if (n <= from) continue;
          var m = m0; if (m.IsAbstract || (m.MethodImplementationFlags & (MethodImplAttributes.InternalCall | MethodImplAttributes.Runtime)) != 0 || (m.Attributes & MethodAttributes.PinvokeImpl) != 0) continue;
          string name = d + "\t" + m0.MetadataToken.ToString("x") + "\t" + t0 + "::" + m0.Name;
          try { if (m.IsGenericMethodDefinition) m = ((MethodInfo)m).MakeGenericMethod(m.GetGenericArguments().Select(x => typeof(object)).ToArray()); } catch (Exception) { continue; }
          var line = System.Text.Encoding.UTF8.GetBytes(n + "\t" + name + "\n"); at.Position = 0; at.Write(line, 0, line.Length); at.SetLength(line.Length); at.Flush();
          try { if (!m.ContainsGenericParameters) m.MethodHandle.GetFunctionPointer(); }
          catch (Exception e) { while (e.InnerException != null) e = e.InnerException; w.WriteLine("BAD\t" + name + "\t" + e.GetType().Name + " " + e.Message.Replace("\n", " ")); }
        }
      }
    }
    w.WriteLine("END\t" + n);
  }
}
