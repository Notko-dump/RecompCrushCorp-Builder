//! Clean-room cross-platform Rust implementation of the RFLib_CNative_2018 C ABI.
//!
//! Provides deterministic, lightweight 3D Voronoi spatial mesh partitioning for
//! Linux x86_64 and Android arm64-v8a so RayFire runtime demolition works cleanly
//! without the Windows-only RFLib_CNative_2018.dll binary.

#![allow(non_snake_case)]

use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr;

const PARAM_SEED: i32 = 10006;
const PARAM_MAX_ELEMENTS: i32 = 10007;
const PARAM_VORONOI_UNI_NUM: i32 = 10015;
const PARAM_VORONOI_IRR_NUM: i32 = 10017;
const PARAM_VORONOI_CUSTOM_POINTS: i32 = 10033;
const PARAM_BRICKS_POINTS: i32 = 10041;
const MAX_FRAGMENTS_CAP: usize = 12;

#[derive(Clone, Default)]
struct InputMesh {
    verts: Vec<[f32; 3]>,
    faces: Vec<[i32; 3]>,
    uv_verts: Vec<[f32; 3]>,
    uv_faces: Vec<[i32; 3]>,
    normal_verts: Vec<[f32; 3]>,
    normal_faces: Vec<[i32; 3]>,
    color_verts: Vec<[f32; 3]>,
    color_faces: Vec<[i32; 3]>,
    selected_faces: Vec<i32>,
}

#[derive(Clone, Default)]
struct FragmentElement {
    verts: Vec<[f32; 3]>,
    normals: Vec<[f32; 3]>,
    uvs: Vec<[f32; 2]>,
    colors: Vec<[f32; 3]>,
    non_sel_tris: Vec<[i32; 3]>,
    orig_face_indices: Vec<i32>,
}

#[derive(Clone)]
struct ShatterState {
    enable_fragmenting: bool,
    _shatter_mode: i32,
    input: InputMesh,
    fragments: Vec<FragmentElement>,
    bool_params: HashMap<i32, bool>,
    int_params: HashMap<i32, i32>,
    float_params: HashMap<i32, f32>,
    point3_params: HashMap<i32, Vec<[f32; 3]>>,
    matrix_params: HashMap<i32, [f32; 16]>,
    damage_enabled: bool,
    cluster_enabled: bool,
}

impl ShatterState {
    fn new(enable_fragmenting: bool, shatter_mode: i32) -> Self {
        Self {
            enable_fragmenting,
            _shatter_mode: shatter_mode,
            input: InputMesh::default(),
            fragments: Vec::new(),
            bool_params: HashMap::new(),
            int_params: HashMap::new(),
            float_params: HashMap::new(),
            point3_params: HashMap::new(),
            matrix_params: HashMap::new(),
            damage_enabled: false,
            cluster_enabled: false,
        }
    }

    fn desired_fragment_count(&self) -> usize {
        if !self.enable_fragmenting {
            return 1;
        }
        if let Some(pts) = self.point3_params.get(&PARAM_VORONOI_CUSTOM_POINTS) {
            if pts.len() >= 2 {
                return pts.len().min(MAX_FRAGMENTS_CAP);
            }
        }
        if let Some(pts) = self.point3_params.get(&PARAM_BRICKS_POINTS) {
            if pts.len() >= 2 {
                return pts.len().min(MAX_FRAGMENTS_CAP);
            }
        }
        let requested = self
            .int_params
            .get(&PARAM_VORONOI_IRR_NUM)
            .copied()
            .filter(|&v| v > 1)
            .or_else(|| self.int_params.get(&PARAM_VORONOI_UNI_NUM).copied().filter(|&v| v > 1))
            .or_else(|| self.int_params.get(&PARAM_MAX_ELEMENTS).copied().filter(|&v| v > 1))
            .unwrap_or(6);
        (requested as usize).clamp(2, MAX_FRAGMENTS_CAP)
    }

    fn compute_fragments(&mut self) {
        self.fragments.clear();
        let num_faces = self.input.faces.len();
        let num_verts = self.input.verts.len();
        if num_faces == 0 || num_verts == 0 {
            return;
        }

        let target_k = self.desired_fragment_count().min(num_faces.max(1));
        if target_k <= 1 || num_faces < 4 {
            let all_faces: Vec<usize> = (0..num_faces).collect();
            if let Some(el) = self.build_element(&all_faces) {
                self.fragments.push(el);
            }
            return;
        }

        let mut min_b = [f32::INFINITY; 3];
        let mut max_b = [f32::NEG_INFINITY; 3];
        for v in &self.input.verts {
            for axis in 0..3 {
                min_b[axis] = min_b[axis].min(v[axis]);
                max_b[axis] = max_b[axis].max(v[axis]);
            }
        }

        let sites = self.build_sites(target_k, min_b, max_b);
        let mut buckets: Vec<Vec<usize>> = vec![Vec::new(); sites.len()];

        for (face_idx, tri) in self.input.faces.iter().enumerate() {
            let i0 = tri[0] as usize;
            let i1 = tri[1] as usize;
            let i2 = tri[2] as usize;
            if i0 >= num_verts || i1 >= num_verts || i2 >= num_verts {
                continue;
            }
            let v0 = self.input.verts[i0];
            let v1 = self.input.verts[i1];
            let v2 = self.input.verts[i2];
            let cx = (v0[0] + v1[0] + v2[0]) * (1.0 / 3.0);
            let cy = (v0[1] + v1[1] + v2[1]) * (1.0 / 3.0);
            let cz = (v0[2] + v1[2] + v2[2]) * (1.0 / 3.0);

            let mut best = 0usize;
            let mut best_d2 = f32::INFINITY;
            for (s_idx, s) in sites.iter().enumerate() {
                let dx = cx - s[0];
                let dy = cy - s[1];
                let dz = cz - s[2];
                let d2 = dx * dx + dy * dy + dz * dz;
                if d2 < best_d2 {
                    best_d2 = d2;
                    best = s_idx;
                }
            }
            buckets[best].push(face_idx);
        }

        for bucket in buckets {
            if !bucket.is_empty() {
                if let Some(el) = self.build_element(&bucket) {
                    self.fragments.push(el);
                }
            }
        }

        if self.fragments.is_empty() {
            let all_faces: Vec<usize> = (0..num_faces).collect();
            if let Some(el) = self.build_element(&all_faces) {
                self.fragments.push(el);
            }
        }
    }

    fn build_sites(&self, k: usize, min_b: [f32; 3], max_b: [f32; 3]) -> Vec<[f32; 3]> {
        if let Some(pts) = self.point3_params.get(&PARAM_VORONOI_CUSTOM_POINTS) {
            if pts.len() >= 2 {
                return pts.iter().take(k).copied().collect();
            }
        }
        let mut state: u64 = self
            .int_params
            .get(&PARAM_SEED)
            .copied()
            .unwrap_or(1337) as u64
            ^ 0x9E37_79B9_7F4A_7C15;
        if state == 0 {
            state = 0x517C_C1B7_2722_0A95;
        }
        let mut next_unit = || -> f32 {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            ((state & 0x00FF_FFFF) as f32) / 16_777_215.0
        };
        let mut sites = Vec::with_capacity(k);
        for idx in 0..k {
            let t = (idx as f32 + 0.5) / (k as f32);
            let rx = (t * 0.65 + next_unit() * 0.35).clamp(0.05, 0.95);
            let ry = next_unit().clamp(0.05, 0.95);
            let rz = next_unit().clamp(0.05, 0.95);
            sites.push([
                min_b[0] + (max_b[0] - min_b[0]) * rx,
                min_b[1] + (max_b[1] - min_b[1]) * ry,
                min_b[2] + (max_b[2] - min_b[2]) * rz,
            ]);
        }
        sites
    }

    fn build_element(&self, face_indices: &[usize]) -> Option<FragmentElement> {
        if face_indices.is_empty() {
            return None;
        }
        let mut el = FragmentElement::default();
        let mut remap: HashMap<(i32, i32, i32, i32), i32> = HashMap::new();
        let num_verts = self.input.verts.len();
        let has_uvs = !self.input.uv_verts.is_empty() && self.input.uv_faces.len() == self.input.faces.len();
        let has_normals =
            !self.input.normal_verts.is_empty() && self.input.normal_faces.len() == self.input.faces.len();
        let has_colors =
            !self.input.color_verts.is_empty() && self.input.color_faces.len() == self.input.faces.len();

        for &f_idx in face_indices {
            let f = self.input.faces[f_idx];
            if (f[0] as usize) >= num_verts || (f[1] as usize) >= num_verts || (f[2] as usize) >= num_verts {
                continue;
            }
            let uv_f = if has_uvs { self.input.uv_faces[f_idx] } else { [0, 0, 0] };
            let n_f = if has_normals { self.input.normal_faces[f_idx] } else { [0, 0, 0] };
            let c_f = if has_colors { self.input.color_faces[f_idx] } else { [0, 0, 0] };

            let mut out_tri = [0i32; 3];
            for corner in 0..3 {
                let vi = f[corner];
                let uvi = if has_uvs { uv_f[corner] } else { -1 };
                let ni = if has_normals { n_f[corner] } else { -1 };
                let ci = if has_colors { c_f[corner] } else { -1 };
                let key = (vi, uvi, ni, ci);
                let new_idx = if let Some(&existing) = remap.get(&key) {
                    existing
                } else {
                    let idx = el.verts.len() as i32;
                    el.verts.push(self.input.verts[vi as usize]);

                    let uv = if uvi >= 0 && (uvi as usize) < self.input.uv_verts.len() {
                        let u = self.input.uv_verts[uvi as usize];
                        [u[0], u[1]]
                    } else {
                        [0.0, 0.0]
                    };
                    el.uvs.push(uv);

                    let normal = if ni >= 0 && (ni as usize) < self.input.normal_verts.len() {
                        self.input.normal_verts[ni as usize]
                    } else {
                        [0.0, 1.0, 0.0]
                    };
                    el.normals.push(normal);

                    let color = if ci >= 0 && (ci as usize) < self.input.color_verts.len() {
                        self.input.color_verts[ci as usize]
                    } else {
                        [1.0, 1.0, 1.0]
                    };
                    el.colors.push(color);

                    remap.insert(key, idx);
                    idx
                };
                out_tri[corner] = new_idx;
            }
            el.non_sel_tris.push(out_tri);
            el.orig_face_indices.push(f_idx as i32);
        }

        if el.non_sel_tris.is_empty() {
            None
        } else {
            Some(el)
        }
    }
}

unsafe fn deref_state<'a>(shatter_ptr: *mut *mut c_void) -> Option<&'a mut ShatterState> {
    if shatter_ptr.is_null() {
        return None;
    }
    let raw = unsafe { *shatter_ptr };
    if raw.is_null() {
        return None;
    }
    Some(unsafe { &mut *(raw as *mut ShatterState) })
}

#[unsafe(no_mangle)]
pub extern "C" fn GetTestIntValue(value: i32) -> i32 {
    value
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn GetStatistics(
    shatter_ptr: *mut *mut c_void,
    _time: i32,
    num_verts: *mut i32,
    num_elements: *mut i32,
    num_debris: *mut i32,
) {
    let (v, e) = match unsafe { deref_state(shatter_ptr) } {
        Some(s) => (
            s.fragments.iter().map(|f| f.verts.len()).sum::<usize>() as i32,
            s.fragments.len() as i32,
        ),
        None => (0, 0),
    };
    if !num_verts.is_null() {
        unsafe { *num_verts = v };
    }
    if !num_elements.is_null() {
        unsafe { *num_elements = e };
    }
    if !num_debris.is_null() {
        unsafe { *num_debris = 0 };
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn GetNumTetraCells(shatter_ptr: *mut *mut c_void) -> i32 {
    match unsafe { deref_state(shatter_ptr) } {
        Some(s) => s.fragments.len() as i32,
        None => 0,
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn New(enable_fragmenting: i32, shatter_mode: i32) -> *mut c_void {
    let boxed = Box::new(ShatterState::new(enable_fragmenting != 0, shatter_mode));
    Box::into_raw(boxed) as *mut c_void
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Clone(orig: *mut *mut c_void) -> *mut c_void {
    match unsafe { deref_state(orig) } {
        Some(state) => Box::into_raw(Box::new(state.clone())) as *mut c_void,
        None => New(1, 0),
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Delete(obj: *mut c_void) {
    if !obj.is_null() {
        unsafe {
            drop(Box::from_raw(obj as *mut ShatterState));
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn AddExtraUVWs(_num_uv_verts: i32, _uv_verts: *const f32) {}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn SetInputMesh(
    shatter_ptr: *mut *mut c_void,
    num_verts: i32,
    verts: *const f32,
    num_faces: i32,
    faces: *const i32,
    num_uv_verts: i32,
    uv_verts: *const f32,
    uv_faces: *const i32,
    num_normal_verts: i32,
    normal_verts: *const f32,
    normal_faces: *const i32,
    num_color_verts: i32,
    color_verts: *const f32,
    color_faces: *const i32,
    selected_faces: *const i32,
    _simple_mode: i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    if num_verts <= 0 || num_faces <= 0 || verts.is_null() || faces.is_null() {
        return 1;
    }

    let nv = num_verts as usize;
    let nf = num_faces as usize;
    let mut mesh = InputMesh::default();

    mesh.verts.reserve(nv);
    for i in 0..nv {
        let base = i * 3;
        mesh.verts.push(unsafe { [*verts.add(base), *verts.add(base + 1), *verts.add(base + 2)] });
    }

    mesh.faces.reserve(nf);
    for i in 0..nf {
        let base = i * 3;
        mesh.faces.push(unsafe { [*faces.add(base), *faces.add(base + 1), *faces.add(base + 2)] });
    }

    if num_uv_verts > 0 && !uv_verts.is_null() {
        let nuv = num_uv_verts as usize;
        mesh.uv_verts.reserve(nuv);
        for i in 0..nuv {
            let base = i * 3;
            mesh.uv_verts
                .push(unsafe { [*uv_verts.add(base), *uv_verts.add(base + 1), *uv_verts.add(base + 2)] });
        }
    }
    if !uv_faces.is_null() && !mesh.uv_verts.is_empty() {
        mesh.uv_faces.reserve(nf);
        for i in 0..nf {
            let base = i * 3;
            mesh.uv_faces
                .push(unsafe { [*uv_faces.add(base), *uv_faces.add(base + 1), *uv_faces.add(base + 2)] });
        }
    }

    if num_normal_verts > 0 && !normal_verts.is_null() {
        let nn = num_normal_verts as usize;
        mesh.normal_verts.reserve(nn);
        for i in 0..nn {
            let base = i * 3;
            mesh.normal_verts.push(unsafe {
                [*normal_verts.add(base), *normal_verts.add(base + 1), *normal_verts.add(base + 2)]
            });
        }
    }
    if !normal_faces.is_null() && !mesh.normal_verts.is_empty() {
        mesh.normal_faces.reserve(nf);
        for i in 0..nf {
            let base = i * 3;
            mesh.normal_faces.push(unsafe {
                [*normal_faces.add(base), *normal_faces.add(base + 1), *normal_faces.add(base + 2)]
            });
        }
    }

    if num_color_verts > 0 && !color_verts.is_null() {
        let nc = num_color_verts as usize;
        mesh.color_verts.reserve(nc);
        for i in 0..nc {
            let base = i * 3;
            mesh.color_verts.push(unsafe {
                [*color_verts.add(base), *color_verts.add(base + 1), *color_verts.add(base + 2)]
            });
        }
    }
    if !color_faces.is_null() && !mesh.color_verts.is_empty() {
        mesh.color_faces.reserve(nf);
        for i in 0..nf {
            let base = i * 3;
            mesh.color_faces.push(unsafe {
                [*color_faces.add(base), *color_faces.add(base + 1), *color_faces.add(base + 2)]
            });
        }
    }

    if !selected_faces.is_null() {
        mesh.selected_faces.reserve(nf);
        for i in 0..nf {
            mesh.selected_faces.push(unsafe { *selected_faces.add(i) });
        }
    }

    state.input = mesh;
    state.fragments.clear();
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn GetInputMeshData(
    shatter_ptr: *mut *mut c_void,
    num_verts: *mut i32,
    num_faces: *mut i32,
    num_uv_verts: *mut i32,
    num_normal_verts: *mut i32,
    num_color_verts: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    if !num_verts.is_null() {
        unsafe { *num_verts = state.input.verts.len() as i32 };
    }
    if !num_faces.is_null() {
        unsafe { *num_faces = state.input.faces.len() as i32 };
    }
    if !num_uv_verts.is_null() {
        unsafe { *num_uv_verts = state.input.uv_verts.len() as i32 };
    }
    if !num_normal_verts.is_null() {
        unsafe { *num_normal_verts = state.input.normal_verts.len() as i32 };
    }
    if !num_color_verts.is_null() {
        unsafe { *num_color_verts = state.input.color_verts.len() as i32 };
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn GetInputMesh(
    shatter_ptr: *mut *mut c_void,
    verts: *mut f32,
    faces: *mut i32,
    uv_verts: *mut f32,
    uv_faces: *mut i32,
    normal_verts: *mut f32,
    normal_faces: *mut i32,
    color_verts: *mut f32,
    color_faces: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    if !verts.is_null() {
        for (i, v) in state.input.verts.iter().enumerate() {
            unsafe {
                *verts.add(i * 3) = v[0];
                *verts.add(i * 3 + 1) = v[1];
                *verts.add(i * 3 + 2) = v[2];
            }
        }
    }
    if !faces.is_null() {
        for (i, f) in state.input.faces.iter().enumerate() {
            unsafe {
                *faces.add(i * 3) = f[0];
                *faces.add(i * 3 + 1) = f[1];
                *faces.add(i * 3 + 2) = f[2];
            }
        }
    }
    if !uv_verts.is_null() {
        for (i, v) in state.input.uv_verts.iter().enumerate() {
            unsafe {
                *uv_verts.add(i * 3) = v[0];
                *uv_verts.add(i * 3 + 1) = v[1];
                *uv_verts.add(i * 3 + 2) = v[2];
            }
        }
    }
    if !uv_faces.is_null() {
        for (i, f) in state.input.uv_faces.iter().enumerate() {
            unsafe {
                *uv_faces.add(i * 3) = f[0];
                *uv_faces.add(i * 3 + 1) = f[1];
                *uv_faces.add(i * 3 + 2) = f[2];
            }
        }
    }
    if !normal_verts.is_null() {
        for (i, v) in state.input.normal_verts.iter().enumerate() {
            unsafe {
                *normal_verts.add(i * 3) = v[0];
                *normal_verts.add(i * 3 + 1) = v[1];
                *normal_verts.add(i * 3 + 2) = v[2];
            }
        }
    }
    if !normal_faces.is_null() {
        for (i, f) in state.input.normal_faces.iter().enumerate() {
            unsafe {
                *normal_faces.add(i * 3) = f[0];
                *normal_faces.add(i * 3 + 1) = f[1];
                *normal_faces.add(i * 3 + 2) = f[2];
            }
        }
    }
    if !color_verts.is_null() {
        for (i, v) in state.input.color_verts.iter().enumerate() {
            unsafe {
                *color_verts.add(i * 3) = v[0];
                *color_verts.add(i * 3 + 1) = v[1];
                *color_verts.add(i * 3 + 2) = v[2];
            }
        }
    }
    if !color_faces.is_null() {
        for (i, f) in state.input.color_faces.iter().enumerate() {
            unsafe {
                *color_faces.add(i * 3) = f[0];
                *color_faces.add(i * 3 + 1) = f[1];
                *color_faces.add(i * 3 + 2) = f[2];
            }
        }
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Sl_Compute(
    shatter_ptr: *mut *mut c_void,
    num_elements: *mut i32,
    _num_marked: i32,
    _marked: *const i32,
    _rebuild_cells: i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    state.compute_fragments();
    if !num_elements.is_null() {
        unsafe { *num_elements = state.fragments.len() as i32 };
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Sl_ElementData(
    shatter_ptr: *mut *mut c_void,
    element_index: i32,
    num_verts: *mut i32,
    num_non_selected_faces: *mut i32,
    num_selected_faces: *mut i32,
    num_uv_channels: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    if element_index < 0 || (element_index as usize) >= state.fragments.len() {
        return 1;
    }
    let el = &state.fragments[element_index as usize];
    if !num_verts.is_null() {
        unsafe { *num_verts = el.verts.len() as i32 };
    }
    if !num_non_selected_faces.is_null() {
        unsafe { *num_non_selected_faces = el.non_sel_tris.len() as i32 };
    }
    if !num_selected_faces.is_null() {
        unsafe { *num_selected_faces = 0 };
    }
    if !num_uv_channels.is_null() {
        unsafe { *num_uv_channels = 1 };
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Sl_ElementMesh(
    shatter_ptr: *mut *mut c_void,
    element_index: i32,
    verts: *mut f32,
    non_sel_triangles: *mut i32,
    _sel_triangles: *mut i32,
    uvs: *mut f32,
    normals: *mut f32,
    colors: *mut f32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    if element_index < 0 || (element_index as usize) >= state.fragments.len() {
        return 1;
    }
    let el = &state.fragments[element_index as usize];
    if !verts.is_null() {
        for (i, v) in el.verts.iter().enumerate() {
            unsafe {
                *verts.add(i * 3) = v[0];
                *verts.add(i * 3 + 1) = v[1];
                *verts.add(i * 3 + 2) = v[2];
            }
        }
    }
    if !normals.is_null() {
        for (i, n) in el.normals.iter().enumerate() {
            unsafe {
                *normals.add(i * 3) = n[0];
                *normals.add(i * 3 + 1) = n[1];
                *normals.add(i * 3 + 2) = n[2];
            }
        }
    }
    if !uvs.is_null() {
        for (i, uv) in el.uvs.iter().enumerate() {
            unsafe {
                *uvs.add(i * 2) = uv[0];
                *uvs.add(i * 2 + 1) = uv[1];
            }
        }
    }
    if !colors.is_null() {
        for (i, c) in el.colors.iter().enumerate() {
            unsafe {
                *colors.add(i * 3) = c[0];
                *colors.add(i * 3 + 1) = c[1];
                *colors.add(i * 3 + 2) = c[2];
            }
        }
    }
    if !non_sel_triangles.is_null() {
        for (i, t) in el.non_sel_tris.iter().enumerate() {
            unsafe {
                *non_sel_triangles.add(i * 3) = t[0];
                *non_sel_triangles.add(i * 3 + 1) = t[1];
                *non_sel_triangles.add(i * 3 + 2) = t[2];
            }
        }
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn GetElementOrigInds(
    shatter_ptr: *mut *mut c_void,
    el_index: i32,
    _num_selected_faces: i32,
    num_non_selected_faces: i32,
    non_selected_faces_inds: *mut i32,
    _kind: i32,
) {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return;
    };
    if non_selected_faces_inds.is_null()
        || el_index < 0
        || (el_index as usize) >= state.fragments.len()
    {
        return;
    }
    let el = &state.fragments[el_index as usize];
    let count = (num_non_selected_faces.max(0) as usize).min(el.orig_face_indices.len());
    for i in 0..count {
        unsafe {
            *non_selected_faces_inds.add(i) = el.orig_face_indices[i];
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn DisableSafeMode(_shatter_ptr: *mut *mut c_void, _disable: i32) {}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Cl_Compute(
    shatter_ptr: *mut *mut c_void,
    _time: i32,
    num_verts: *mut i32,
    num_faces: *mut i32,
    num_uv_verts: *mut i32,
    num_normal_verts: *mut i32,
    num_color_verts: *mut i32,
    _explode_flag: i32,
    num_elements: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    state.compute_fragments();
    let total_verts: usize = state.fragments.iter().map(|f| f.verts.len()).sum();
    let total_faces: usize = state.fragments.iter().map(|f| f.non_sel_tris.len()).sum();
    if !num_verts.is_null() {
        unsafe { *num_verts = total_verts as i32 };
    }
    if !num_faces.is_null() {
        unsafe { *num_faces = total_faces as i32 };
    }
    if !num_uv_verts.is_null() {
        unsafe { *num_uv_verts = total_verts as i32 };
    }
    if !num_normal_verts.is_null() {
        unsafe { *num_normal_verts = total_verts as i32 };
    }
    if !num_color_verts.is_null() {
        unsafe { *num_color_verts = total_verts as i32 };
    }
    if !num_elements.is_null() {
        unsafe { *num_elements = state.fragments.len() as i32 };
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Cl_GetFinalMesh(
    shatter_ptr: *mut *mut c_void,
    _time: i32,
    _explode: i32,
    verts: *mut f32,
    faces: *mut i32,
    uv_verts: *mut f32,
    uv_faces: *mut i32,
    normal_verts: *mut f32,
    normal_faces: *mut i32,
    color_verts: *mut f32,
    color_faces: *mut i32,
    selected_faces: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 1;
    };
    let mut v_off = 0usize;
    let mut f_off = 0usize;
    for el in &state.fragments {
        for (i, v) in el.verts.iter().enumerate() {
            let idx = (v_off + i) * 3;
            if !verts.is_null() {
                unsafe {
                    *verts.add(idx) = v[0];
                    *verts.add(idx + 1) = v[1];
                    *verts.add(idx + 2) = v[2];
                }
            }
            if !uv_verts.is_null() {
                let uv = el.uvs[i];
                unsafe {
                    *uv_verts.add(idx) = uv[0];
                    *uv_verts.add(idx + 1) = uv[1];
                    *uv_verts.add(idx + 2) = 0.0;
                }
            }
            if !normal_verts.is_null() {
                let n = el.normals[i];
                unsafe {
                    *normal_verts.add(idx) = n[0];
                    *normal_verts.add(idx + 1) = n[1];
                    *normal_verts.add(idx + 2) = n[2];
                }
            }
            if !color_verts.is_null() {
                let c = el.colors[i];
                unsafe {
                    *color_verts.add(idx) = c[0];
                    *color_verts.add(idx + 1) = c[1];
                    *color_verts.add(idx + 2) = c[2];
                }
            }
        }
        for (i, t) in el.non_sel_tris.iter().enumerate() {
            let fi = (f_off + i) * 3;
            let a = t[0] + v_off as i32;
            let b = t[1] + v_off as i32;
            let c = t[2] + v_off as i32;
            for dst in [faces, uv_faces, normal_faces, color_faces] {
                if !dst.is_null() {
                    unsafe {
                        *dst.add(fi) = a;
                        *dst.add(fi + 1) = b;
                        *dst.add(fi + 2) = c;
                    }
                }
            }
            if !selected_faces.is_null() {
                unsafe { *selected_faces.add(f_off + i) = 0 };
            }
        }
        v_off += el.verts.len();
        f_off += el.non_sel_tris.len();
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn Cl_GetExplodeElement(
    shatter_ptr: *mut *mut c_void,
    _time: i32,
    index: i32,
    vertices: *mut i32,
    triangles: *mut i32,
    uv_verts: *mut i32,
    uv_triangles: *mut i32,
    normal_verts: *mut i32,
    normal_triangles: *mut i32,
    color_verts: *mut i32,
    color_triangles: *mut i32,
    num_verts: *mut i32,
    num_triangles: *mut i32,
    num_uv_verts: *mut i32,
    num_normal_verts: *mut i32,
    num_color_verts: *mut i32,
) -> i32 {
    let Some(state) = (unsafe { deref_state(shatter_ptr) }) else {
        return 0;
    };
    if index < 0 || (index as usize) >= state.fragments.len() {
        return 0;
    }
    let idx = index as usize;
    let v_off: usize = state.fragments[..idx].iter().map(|f| f.verts.len()).sum();
    let f_off: usize = state.fragments[..idx].iter().map(|f| f.non_sel_tris.len()).sum();
    let el = &state.fragments[idx];

    for i in 0..el.verts.len() {
        let gv = (v_off + i) as i32;
        for dst in [vertices, uv_verts, normal_verts, color_verts] {
            if !dst.is_null() {
                unsafe { *dst.add(i) = gv };
            }
        }
    }
    for i in 0..el.non_sel_tris.len() {
        let gf = (f_off + i) as i32;
        for dst in [triangles, uv_triangles, normal_triangles, color_triangles] {
            if !dst.is_null() {
                unsafe { *dst.add(i) = gf };
            }
        }
    }

    let nv = el.verts.len() as i32;
    let nf = el.non_sel_tris.len() as i32;
    if !num_verts.is_null() {
        unsafe { *num_verts = nv };
    }
    if !num_triangles.is_null() {
        unsafe { *num_triangles = nf };
    }
    if !num_uv_verts.is_null() {
        unsafe { *num_uv_verts = nv };
    }
    if !num_normal_verts.is_null() {
        unsafe { *num_normal_verts = nv };
    }
    if !num_color_verts.is_null() {
        unsafe { *num_color_verts = nv };
    }
    1
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn InitDamageParams(shatter_ptr: *mut *mut c_void, enable: i32) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.damage_enabled = enable != 0;
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn InitClusterParams(shatter_ptr: *mut *mut c_void, enable: i32) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.cluster_enabled = enable != 0;
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateClAll(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateClMaterial(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateClColor(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateClSTR(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateUVWMapping(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn RestoreVNormals(_shatter_ptr: *mut *mut c_void) -> i32 {
    1
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmAll(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmTotal(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmMaterial(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmSTR(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmInner(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmBySize(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmRandom(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmScratches(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmChunks(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateDmNoise(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateFrVertices(_shatter_ptr: *mut *mut c_void, _invalidate_elements: i32) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateFrElements(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateFrSlice(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateFrMaterial(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateVerts(_shatter_ptr: *mut *mut c_void, _invalidate_elements: i32) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateElements(_shatter_ptr: *mut *mut c_void) {}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn InvalidateInput(shatter_ptr: *mut *mut c_void) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.fragments.clear();
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getCountPoint3(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    count_value: *mut i32,
) {
    if count_value.is_null() {
        return;
    }
    let count = unsafe { deref_state(shatter_ptr) }
        .and_then(|s| s.point3_params.get(&param_id))
        .map(|v| v.len() as i32)
        .unwrap_or(0);
    unsafe { *count_value = count };
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setCountPoint3(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    count_value: i32,
) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        let len = count_value.clamp(0, 4096) as usize;
        s.point3_params.entry(param_id).or_default().resize(len, [0.0; 3]);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getParamBool(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *mut i32,
    _index: i32,
) {
    if value.is_null() {
        return;
    }
    let v = unsafe { deref_state(shatter_ptr) }
        .and_then(|s| s.bool_params.get(&param_id).copied())
        .unwrap_or(false);
    unsafe { *value = if v { 1 } else { 0 } };
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setParamBool(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: i32,
    _index: i32,
) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.bool_params.insert(param_id, value != 0);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getParamInteger(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *mut i32,
    _index: i32,
) {
    if value.is_null() {
        return;
    }
    let v = unsafe { deref_state(shatter_ptr) }
        .and_then(|s| s.int_params.get(&param_id).copied())
        .unwrap_or(0);
    unsafe { *value = v };
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setParamInteger(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: i32,
    _index: i32,
) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.int_params.insert(param_id, value);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getParamFloat(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *mut f32,
    _index: i32,
) {
    if value.is_null() {
        return;
    }
    let v = unsafe { deref_state(shatter_ptr) }
        .and_then(|s| s.float_params.get(&param_id).copied())
        .unwrap_or(0.0);
    unsafe { *value = v };
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setParamFloat(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: f32,
    _index: i32,
) {
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        s.float_params.insert(param_id, value);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getParamPoint3(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *mut f32,
    index: i32,
) {
    if value.is_null() || index < 0 {
        return;
    }
    let pt = unsafe { deref_state(shatter_ptr) }
        .and_then(|s| s.point3_params.get(&param_id))
        .and_then(|vec| vec.get(index as usize).copied())
        .unwrap_or([0.0; 3]);
    unsafe {
        *value = pt[0];
        *value.add(1) = pt[1];
        *value.add(2) = pt[2];
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setParamPoint3(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *const f32,
    index: i32,
) {
    if value.is_null() || index < 0 || index >= 4096 {
        return;
    }
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        let vec = s.point3_params.entry(param_id).or_default();
        let idx = index as usize;
        if vec.len() <= idx {
            vec.resize(idx + 1, [0.0; 3]);
        }
        vec[idx] = unsafe { [*value, *value.add(1), *value.add(2)] };
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn getParamMatrix4x4(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *mut *mut f32,
    _index: i32,
) {
    if value.is_null() {
        return;
    }
    let Some(s) = (unsafe { deref_state(shatter_ptr) }) else {
        return;
    };
    let mat = s.matrix_params.get(&param_id).copied().unwrap_or([
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]);
    let dst = unsafe { *value };
    if !dst.is_null() {
        unsafe { ptr::copy_nonoverlapping(mat.as_ptr(), dst, 16) };
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn setParamMatrix4x4(
    shatter_ptr: *mut *mut c_void,
    param_id: i32,
    _time: i32,
    value: *const *const f32,
    _index: i32,
) {
    if value.is_null() {
        return;
    }
    let src = unsafe { *value };
    if src.is_null() {
        return;
    }
    if let Some(s) = unsafe { deref_state(shatter_ptr) } {
        let mut mat = [0.0f32; 16];
        unsafe { ptr::copy_nonoverlapping(src, mat.as_mut_ptr(), 16) };
        s.matrix_params.insert(param_id, mat);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fragments_cube_mesh_via_simple_compute() {
        let mut handle = New(1, 1);
        assert!(!handle.is_null());

        let verts: [f32; 24] = [
            0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0,
        ];
        let faces: [i32; 36] = [
            0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4,
            2, 3, 7, 2, 7, 6, 0, 4, 7, 0, 7, 3, 1, 2, 6, 1, 6, 5,
        ];
        let uvs = [0.0f32; 24];
        let normals = [0.0f32, 1.0, 0.0].repeat(8);
        let sel = [0i32; 12];

        unsafe {
            setParamInteger(&mut handle, PARAM_VORONOI_IRR_NUM, 0, 4, 0);
            let rc = SetInputMesh(
                &mut handle,
                8,
                verts.as_ptr(),
                12,
                faces.as_ptr(),
                8,
                uvs.as_ptr(),
                faces.as_ptr(),
                8,
                normals.as_ptr(),
                faces.as_ptr(),
                0,
                ptr::null(),
                ptr::null(),
                sel.as_ptr(),
                1,
            );
            assert_eq!(rc, 0);

            let mut elem_count = 0;
            assert_eq!(Sl_Compute(&mut handle, &mut elem_count, 0, ptr::null(), 1), 0);
            assert!(elem_count >= 2 && elem_count <= 4);

            let mut total_faces = 0;
            for idx in 0..elem_count {
                let (mut nv, mut nns, mut ns, mut nuv) = (0, 0, 0, 0);
                assert_eq!(Sl_ElementData(&mut handle, idx, &mut nv, &mut nns, &mut ns, &mut nuv), 0);
                assert!(nv >= 3 && nns >= 1 && nuv == 1);
                let mut out_v = vec![0.0f32; (nv * 3) as usize];
                let mut out_t = vec![0i32; (nns * 3) as usize];
                let mut out_uv = vec![0.0f32; (nv * 2) as usize];
                let mut out_n = vec![0.0f32; (nv * 3) as usize];
                let mut out_c = vec![0.0f32; (nv * 3) as usize];
                assert_eq!(
                    Sl_ElementMesh(
                        &mut handle,
                        idx,
                        out_v.as_mut_ptr(),
                        out_t.as_mut_ptr(),
                        ptr::null_mut(),
                        out_uv.as_mut_ptr(),
                        out_n.as_mut_ptr(),
                        out_c.as_mut_ptr(),
                    ),
                    0
                );
                let mut orig = vec![-1i32; nns as usize];
                GetElementOrigInds(&mut handle, idx, 0, nns, orig.as_mut_ptr(), 1);
                assert!(orig.iter().all(|&f| (0..12).contains(&f)));
                total_faces += nns;
            }
            assert_eq!(total_faces, 12);
            Delete(handle);
        }
    }

    #[test]
    fn fragments_cube_mesh_via_classic_compute() {
        let mut handle = New(1, 0);
        let verts: [f32; 24] = [
            0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0,
        ];
        let faces: [i32; 36] = [
            0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4,
            2, 3, 7, 2, 7, 6, 0, 4, 7, 0, 7, 3, 1, 2, 6, 1, 6, 5,
        ];
        unsafe {
            setParamInteger(&mut handle, PARAM_VORONOI_UNI_NUM, 0, 3, 0);
            assert_eq!(
                SetInputMesh(
                    &mut handle, 8, verts.as_ptr(), 12, faces.as_ptr(),
                    0, ptr::null(), ptr::null(), 0, ptr::null(), ptr::null(),
                    0, ptr::null(), ptr::null(), ptr::null(), 0,
                ),
                0
            );
            let (mut nv, mut nf, mut nuv, mut nn, mut nc, mut nel) = (0, 0, 0, 0, 0, 0);
            assert_eq!(
                Cl_Compute(&mut handle, 0, &mut nv, &mut nf, &mut nuv, &mut nn, &mut nc, 1, &mut nel),
                0
            );
            assert_eq!(nf, 12);
            assert!(nel >= 2 && nel <= 3);
            let mut fv = vec![0.0f32; (nv * 3) as usize];
            let mut ff = vec![0i32; (nf * 3) as usize];
            let mut fuv = vec![0.0f32; (nuv * 3) as usize];
            let mut fuvf = vec![0i32; (nf * 3) as usize];
            let mut fnv = vec![0.0f32; (nn * 3) as usize];
            let mut fnf = vec![0i32; (nf * 3) as usize];
            let mut fcv = vec![0.0f32; (nc * 3) as usize];
            let mut fcf = vec![0i32; (nf * 3) as usize];
            let mut fsel = vec![0i32; nf as usize];
            assert_eq!(
                Cl_GetFinalMesh(
                    &mut handle, 0, 1,
                    fv.as_mut_ptr(), ff.as_mut_ptr(), fuv.as_mut_ptr(), fuvf.as_mut_ptr(),
                    fnv.as_mut_ptr(), fnf.as_mut_ptr(), fcv.as_mut_ptr(), fcf.as_mut_ptr(), fsel.as_mut_ptr(),
                ),
                0
            );
            let (mut ev, mut et, mut euv, mut en, mut ec) = (0, 0, 0, 0, 0);
            let mut vidx = vec![0i32; nv as usize];
            let mut tidx = vec![0i32; nf as usize];
            assert_eq!(
                Cl_GetExplodeElement(
                    &mut handle, 0, 0,
                    vidx.as_mut_ptr(), tidx.as_mut_ptr(),
                    ptr::null_mut(), ptr::null_mut(), ptr::null_mut(), ptr::null_mut(), ptr::null_mut(), ptr::null_mut(),
                    &mut ev, &mut et, &mut euv, &mut en, &mut ec,
                ),
                1
            );
            assert!(ev >= 3 && et >= 1);
            Delete(handle);
        }
    }
}
