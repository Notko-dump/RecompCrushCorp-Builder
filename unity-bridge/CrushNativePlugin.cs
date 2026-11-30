using System;
using System.Runtime.InteropServices;

namespace RecompCrushCorp.UnityBridge
{
    /// <summary>
    /// Drop-in Unity P/Invoke wrapper for the cross-platform Rust `crush_native` plugin
    /// (`Plugins/Android/arm64-v8a/libcrush_native.so`, `Plugins/x86_64/libcrush_native.so`,
    /// or `Plugins/x86_64/crush_native.dll`).
    /// </summary>
    public static class CrushNativePlugin
    {
#if UNITY_IOS && !UNITY_EDITOR
        private const string PluginName = "__Internal";
#else
        private const string PluginName = "crush_native";
#endif

        [StructLayout(LayoutKind.Sequential)]
        public struct NativeVec3
        {
            public float x;
            public float y;
            public float z;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct NativeSliceSummary
        {
            public uint frontVertexCount;
            public uint frontIndexCount;
            public uint backVertexCount;
            public uint backIndexCount;
            public NativeVec3 frontCentroid;
            public NativeVec3 backCentroid;
        }

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern uint crush_native_abi_version();

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern int crush_natural_compare_utf8(
            byte[] leftPtr,
            UIntPtr leftLen,
            byte[] rightPtr,
            UIntPtr rightLen,
            out int outOrder);

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern IntPtr crush_fracture_ctx_new();

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern void crush_fracture_ctx_free(IntPtr ctx);

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern int crush_fracture_set_mesh(
            IntPtr ctx,
            [In] NativeVec3[] vertices,
            UIntPtr vertexCount,
            [In] uint[] indices,
            UIntPtr indexCount);

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern int crush_fracture_slice_plane(
            IntPtr ctx,
            NativeVec3 planeOrigin,
            NativeVec3 planeNormal,
            out NativeSliceSummary outSummary);

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern int crush_fracture_copy_front_mesh(
            IntPtr ctx,
            [Out] NativeVec3[] outVertices,
            UIntPtr outVertexCapacity,
            [Out] uint[] outIndices,
            UIntPtr outIndexCapacity);

        [DllImport(PluginName, CallingConvention = CallingConvention.Cdecl)]
        public static extern int crush_fracture_copy_back_mesh(
            IntPtr ctx,
            [Out] NativeVec3[] outVertices,
            UIntPtr outVertexCapacity,
            [Out] uint[] outIndices,
            UIntPtr outIndexCapacity);
    }
}
