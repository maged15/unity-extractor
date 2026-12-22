using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Rendering;
using UnityEngine;
using UnityEngine.Rendering;

namespace UnityExtractor
{
    /// <summary>
    /// Keeps exactly the shipped keyword combinations of every shader rebuilt from the game.
    ///
    /// A rebuilt pass declares its keywords as groups whose product is a superset of what the game
    /// shipped; this build-time stripper removes every combination the shipped player did not have,
    /// so a normal Unity build compiles the same variant set as the original, and variant selection
    /// at runtime behaves the same. The list is written next to this script
    /// (keyed by shader GUID, then SubShader/Pass index).
    /// </summary>
    public class ShippedShaderVariants : IPreprocessShaders
    {
        const string WhitelistPath = "Assets/Editor/UnityExtractor/shipped-variants.json";

#pragma warning disable 0649 // assigned by JsonUtility
        [Serializable] class PassEntry { public int subshader; public int pass; public string[] combos; }
        [Serializable] class ShaderEntry { public string guid; public string name; public PassEntry[] passes; }
        [Serializable] class Whitelist { public ShaderEntry[] shaders; }
#pragma warning restore 0649

        static Dictionary<string, Dictionary<(int, int), HashSet<string>>> table;

        public int callbackOrder => 0;

        static Dictionary<string, Dictionary<(int, int), HashSet<string>>> Table
        {
            get
            {
                if (table != null) return table;
                table = new Dictionary<string, Dictionary<(int, int), HashSet<string>>>();
                if (!File.Exists(WhitelistPath)) return table;
                var list = JsonUtility.FromJson<Whitelist>(File.ReadAllText(WhitelistPath));
                foreach (ShaderEntry shader in list.shaders)
                {
                    var passes = new Dictionary<(int, int), HashSet<string>>();
                    foreach (PassEntry pass in shader.passes)
                        passes[(pass.subshader, pass.pass)] = new HashSet<string>(pass.combos, StringComparer.Ordinal);
                    table[shader.guid] = passes;
                }
                Debug.Log($"[ShippedShaderVariants] whitelist: {table.Count} rebuilt shaders");
                return table;
            }
        }

        public void OnProcessShader(Shader shader, ShaderSnippetData snippet, IList<ShaderCompilerData> data)
        {
            string guid = AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(shader));
            if (string.IsNullOrEmpty(guid) || !Table.TryGetValue(guid, out var passes)) return;
            var key = ((int)snippet.pass.SubshaderIndex, (int)snippet.pass.PassIndex);
            if (!passes.TryGetValue(key, out var allowed))
            {
                Debug.LogWarning($"[ShippedShaderVariants] {shader.name}: no shipped variants for pass {key}");
                return;
            }
            int before = data.Count;
            for (int i = data.Count - 1; i >= 0; i--)
            {
                IEnumerable<string> names = data[i].shaderKeywordSet.GetShaderKeywords()
                    .Select(k => k.name).Where(n => !string.IsNullOrEmpty(n))
                    .OrderBy(n => n, StringComparer.Ordinal);
                if (!allowed.Contains(string.Join(" ", names))) data.RemoveAt(i);
            }
            Debug.Log($"[ShippedShaderVariants] {shader.name} pass {key} {snippet.shaderType}: kept {data.Count} of {before}");
        }
    }
}
