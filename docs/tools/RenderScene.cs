// Renders one scene of a recovered project into a PNG, without a window. make.sh copies this into a copy of the
// project's Assets/Editor. The scene is opened as it was recovered and not saved; only the camera is moved.
using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class RenderScene
{
    public static void Run()
    {
        EditorSceneManager.OpenScene(Environment.GetEnvironmentVariable("SCENE"));
        var camera = UnityEngine.Object.FindObjectOfType<Camera>();
        // Frame everything that is drawn, except the ground, which is far larger than the rest.
        var seen = UnityEngine.Object.FindObjectsOfType<MeshRenderer>().Where(r => r.name != "Ground").ToArray();
        var box = seen[0].bounds;
        foreach (var r in seen) box.Encapsulate(r.bounds);
        camera.fieldOfView = 32;
        camera.transform.position = box.center + new Vector3(-0.7f, 0.42f, -1f).normalized * box.extents.magnitude * 1.65f;
        camera.transform.LookAt(box.center + new Vector3(0, -1.5f, -4f));

        var target = new RenderTexture(2560, 1440, 24, RenderTextureFormat.ARGB32) { antiAliasing = 8 };
        camera.targetTexture = target;
        camera.Render();
        RenderTexture.active = target;
        var picture = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
        picture.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
        picture.Apply();
        File.WriteAllBytes(Environment.GetEnvironmentVariable("PICTURE"), picture.EncodeToPNG());
        Debug.Log("DOCS rendered " + seen.Length + " renderers");
    }
}
