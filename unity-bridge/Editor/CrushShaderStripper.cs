#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using UnityEditor.Build;
using UnityEditor.Rendering;
using UnityEngine;
using UnityEngine.Rendering;

namespace RecompCrushCorp.Editor
{
    /// <summary>
    /// Strips unused VR, lightmap, debug, DBuffer, and Forward+ shader variants from
    /// heavy multi-variant shaders (especially lilToon) so CI builds finish quickly
    /// and runtime VRAM usage stays low on integrated GPUs.
    /// </summary>
    public sealed class CrushShaderStripper : IPreprocessShaders
    {
        private static readonly ShaderKeyword[] StrippedKeywords =
        {
            new ShaderKeyword("LIGHTMAP_ON"),
            new ShaderKeyword("DIRLIGHTMAP_COMBINED"),
            new ShaderKeyword("DYNAMICLIGHTMAP_ON"),
            new ShaderKeyword("SHADOWS_SHADOWMASK"),
            new ShaderKeyword("LIGHTMAP_SHADOW_MIXING"),
            new ShaderKeyword("FOG_EXP"),
            new ShaderKeyword("FOG_EXP2"),
            new ShaderKeyword("_ADDITIONAL_LIGHTS_VERTEX"),
            new ShaderKeyword("_FORWARD_PLUS"),
            new ShaderKeyword("_DBUFFER_MRT1"),
            new ShaderKeyword("_DBUFFER_MRT2"),
            new ShaderKeyword("_DBUFFER_MRT3"),
            new ShaderKeyword("_LIGHT_COOKIES"),
            new ShaderKeyword("_LIGHT_LAYERS"),
            new ShaderKeyword("_WRITE_RENDERING_LAYERS"),
            new ShaderKeyword("DEBUG_DISPLAY"),
            new ShaderKeyword("DOTS_INSTANCING_ON"),
            new ShaderKeyword("STEREO_INSTANCING_ON"),
            new ShaderKeyword("STEREO_MULTIVIEW_ON"),
            new ShaderKeyword("STEREO_CUBEMAP_RENDER_ON"),
            new ShaderKeyword("UNITY_SINGLE_PASS_STEREO"),
            new ShaderKeyword("EDITOR_VISUALIZATION"),
            new ShaderKeyword("PROBE_VOLUMES_L1"),
            new ShaderKeyword("PROBE_VOLUMES_L2"),
            new ShaderKeyword("EVALUATE_SH_MIXED"),
            new ShaderKeyword("EVALUATE_SH_VERTEX"),
        };

        public int callbackOrder => 100;

        public void OnProcessShader(Shader shader, ShaderSnippetData snippet, IList<ShaderCompilerData> data)
        {
            if (shader == null || data == null || data.Count == 0)
            {
                return;
            }

            bool isLilToon = shader.name.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) >= 0;
            if (!isLilToon)
            {
                return;
            }

            if (snippet.passType == PassType.Meta || snippet.passType == PassType.MotionVectors)
            {
                data.Clear();
                return;
            }

            for (int i = data.Count - 1; i >= 0; i--)
            {
                ShaderKeywordSet ks = data[i].shaderKeywordSet;
                for (int k = 0; k < StrippedKeywords.Length; k++)
                {
                    if (ks.IsEnabled(StrippedKeywords[k]))
                    {
                        data.RemoveAt(i);
                        break;
                    }
                }
            }
        }
    }
}
#endif
