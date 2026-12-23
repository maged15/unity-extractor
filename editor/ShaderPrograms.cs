using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEngine;

namespace UnityExtractor
{
    /// <summary>
    /// Imports a rebuilt shader again after one of its programs was edited.
    ///
    /// The programs of Foo.shader are in the folder Foo_programs~ beside it. Unity does not look into folders
    /// whose name ends in ~, which spares it from importing every program as an asset of its own, but it does
    /// not notice changes in them either. This looks for changes when the editor starts, when its window is
    /// activated, and before a build. It then writes a new PROGRAMS_VERSION into the shader, because Unity
    /// takes compiled programs from its cache as long as the shader's own text is the same.
    /// </summary>
    public class ShaderPrograms : AssetPostprocessor, IPreprocessBuildWithReport
    {
        const string StatePath = "Library/UnityExtractorShaderPrograms.txt";   // "path<tab>fingerprint" at the last import

        static Task<Dictionary<string, string>> looking;

        public int callbackOrder => int.MinValue;

        public void OnPreprocessBuild(BuildReport report) => Import(Fingerprints(Shaders()));

        [InitializeOnLoadMethod]
        static void Watch()
        {
            if (Application.isBatchMode) return;
            EditorApplication.delayCall += Look;
            EditorApplication.focusChanged += active => { if (active) Look(); };
        }

        static void Look()
        {
            if (looking != null || EditorApplication.isPlayingOrWillChangePlaymode) return;
            string[] shaders = Shaders();
            looking = Task.Run(() => Fingerprints(shaders));
            EditorApplication.update += Finish;
        }

        static void Finish()
        {
            if (!looking.IsCompleted) return;
            EditorApplication.update -= Finish;
            Task<Dictionary<string, string>> done = looking;
            looking = null;
            if (done.Status == TaskStatus.RanToCompletion) Import(done.Result);
        }

        static string Folder(string shader) => shader.Substring(0, shader.Length - ".shader".Length) + "_programs~";

        static string[] Shaders() => AssetDatabase.FindAssets("t:Shader", new[] { "Assets" }).Select(AssetDatabase.GUIDToAssetPath)
            .Where(p => p.EndsWith(".shader", StringComparison.Ordinal) && Directory.Exists(Folder(p))).Distinct().ToArray();

        static Dictionary<string, string> Fingerprints(IEnumerable<string> shaders) => shaders.ToDictionary(s => s, Fingerprint);

        static string Fingerprint(string shader)
        {
            ulong hash = 14695981039346656037;
            foreach (FileInfo f in new DirectoryInfo(Folder(shader)).GetFiles().OrderBy(f => f.Name, StringComparer.Ordinal))
                foreach (char c in f.Name + "|" + f.Length + "|" + f.LastWriteTimeUtc.Ticks + "\n")
                    hash = (hash ^ c) * 1099511628211;
            return hash.ToString("x16");
        }

        static Dictionary<string, string> Read()
        {
            var state = new Dictionary<string, string>();
            if (File.Exists(StatePath))
                foreach (string[] line in File.ReadAllLines(StatePath).Select(l => l.Split('\t')).Where(l => l.Length == 2))
                    state[line[0]] = line[1];
            return state;
        }

        static void Import(Dictionary<string, string> now)
        {
            Dictionary<string, string> state = Read();
            foreach (string shader in now.Keys.Where(s => state.TryGetValue(s, out string then) && then != now[s]).ToArray())
            {
                Debug.Log("[ShaderPrograms] programs changed, importing again: " + shader);
                string text = File.ReadAllText(shader);
                File.WriteAllText(shader, Regex.Replace(text, @"(#define PROGRAMS_VERSION )\w+", "${1}0x" + now[shader].Substring(0, 8)));
                AssetDatabase.ImportAsset(shader, ImportAssetOptions.ForceUpdate);
            }
        }

        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] movedFrom)
        {
            var again = new List<string>();
            for (int i = 0; i < moved.Length; i++)
            {
                string from = movedFrom[i], to = moved[i];                       // Unity leaves the folder where it was
                if (!from.EndsWith(".shader", StringComparison.Ordinal) || !to.EndsWith(".shader", StringComparison.Ordinal) || !Directory.Exists(Folder(from)) || Directory.Exists(Folder(to))) continue;
                Directory.Move(Folder(from), Folder(to));
                string before = "\"" + Path.GetFileName(Folder(from)) + "/", after = "\"" + Path.GetFileName(Folder(to)) + "/";
                if (before != after) File.WriteAllText(to, File.ReadAllText(to).Replace(before, after));
                again.Add(to);
            }
            string[] shaders = imported.Concat(moved).Where(p => p.EndsWith(".shader", StringComparison.Ordinal) && Directory.Exists(Folder(p))).Distinct().ToArray();
            if (shaders.Length == 0) return;
            Dictionary<string, string> state = Read();
            foreach (string gone in deleted.Concat(movedFrom)) state.Remove(gone);
            foreach (string shader in shaders) state[shader] = Fingerprint(shader);
            File.WriteAllLines(StatePath, state.OrderBy(e => e.Key, StringComparer.Ordinal).Select(e => e.Key + "\t" + e.Value));
            foreach (string shader in again) AssetDatabase.ImportAsset(shader, ImportAssetOptions.ForceUpdate);
        }
    }
}
