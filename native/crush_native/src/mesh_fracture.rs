//! Cross-platform planar mesh slicing engine serving as a portable native
//! foundation for replacing Windows-only `RFLib_CNative_2018.dll` runtime slices.

use std::ops::{Add, Mul, Sub};

const PLANE_EPSILON: f32 = 1e-6;
const MIN_NORMAL_LEN_SQ: f32 = 1e-12;

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CrushVec3 {
    pub x: f32,
    pub y: f32,
    pub z: f32,
}

impl CrushVec3 {
    pub const ZERO: Self = Self {
        x: 0.0,
        y: 0.0,
        z: 0.0,
    };

    pub fn dot(self, other: Self) -> f32 {
        self.x * other.x + self.y * other.y + self.z * other.z
    }

    pub fn normalized(self) -> Option<Self> {
        let len_sq = self.dot(self);
        if len_sq < MIN_NORMAL_LEN_SQ {
            return None;
        }
        let inv = 1.0 / len_sq.sqrt();
        Some(self * inv)
    }
}

impl Add for CrushVec3 {
    type Output = Self;

    fn add(self, rhs: Self) -> Self {
        Self {
            x: self.x + rhs.x,
            y: self.y + rhs.y,
            z: self.z + rhs.z,
        }
    }
}

impl Sub for CrushVec3 {
    type Output = Self;

    fn sub(self, rhs: Self) -> Self {
        Self {
            x: self.x - rhs.x,
            y: self.y - rhs.y,
            z: self.z - rhs.z,
        }
    }
}

impl Mul<f32> for CrushVec3 {
    type Output = Self;

    fn mul(self, rhs: f32) -> Self {
        Self {
            x: self.x * rhs,
            y: self.y * rhs,
            z: self.z * rhs,
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CrushSliceSummary {
    pub front_vertex_count: u32,
    pub front_index_count: u32,
    pub back_vertex_count: u32,
    pub back_index_count: u32,
    pub front_centroid: CrushVec3,
    pub back_centroid: CrushVec3,
}

#[derive(Default)]
pub struct MeshPiece {
    pub vertices: Vec<CrushVec3>,
    pub indices: Vec<u32>,
}

impl MeshPiece {
    fn push_triangle(&mut self, a: CrushVec3, b: CrushVec3, c: CrushVec3) {
        let base = self.vertices.len() as u32;
        self.vertices.push(a);
        self.vertices.push(b);
        self.vertices.push(c);
        self.indices.push(base);
        self.indices.push(base + 1);
        self.indices.push(base + 2);
    }

    fn centroid(&self) -> CrushVec3 {
        if self.vertices.is_empty() {
            return CrushVec3::ZERO;
        }
        let mut sum = CrushVec3::ZERO;
        for v in &self.vertices {
            sum = sum + *v;
        }
        sum * (1.0 / (self.vertices.len() as f32))
    }
}

/// Holds input mesh geometry and the latest front/back slice output across FFI calls.
#[derive(Default)]
pub struct FractureContext {
    input_vertices: Vec<CrushVec3>,
    input_indices: Vec<u32>,
    pub front: MeshPiece,
    pub back: MeshPiece,
}

impl FractureContext {
    pub fn set_input_mesh(&mut self, vertices: &[CrushVec3], indices: &[u32]) -> Result<(), &'static str> {
        if indices.len() % 3 != 0 {
            return Err("Triangle index count must be a multiple of 3.");
        }
        for &idx in indices {
            if (idx as usize) >= vertices.len() {
                return Err("Triangle index out of vertex buffer bounds.");
            }
        }
        self.input_vertices.clear();
        self.input_vertices.extend_from_slice(vertices);
        self.input_indices.clear();
        self.input_indices.extend_from_slice(indices);
        Ok(())
    }

    pub fn slice_by_plane(
        &mut self,
        plane_origin: CrushVec3,
        plane_normal: CrushVec3,
    ) -> Result<CrushSliceSummary, &'static str> {
        let normal = plane_normal
            .normalized()
            .ok_or("Slice plane normal cannot be zero-length.")?;

        self.front.vertices.clear();
        self.front.indices.clear();
        self.back.vertices.clear();
        self.back.indices.clear();

        for tri in self.input_indices.chunks_exact(3) {
            let v0 = self.input_vertices[tri[0] as usize];
            let v1 = self.input_vertices[tri[1] as usize];
            let v2 = self.input_vertices[tri[2] as usize];
            split_triangle(v0, v1, v2, plane_origin, normal, &mut self.front, &mut self.back);
        }

        Ok(CrushSliceSummary {
            front_vertex_count: self.front.vertices.len() as u32,
            front_index_count: self.front.indices.len() as u32,
            back_vertex_count: self.back.vertices.len() as u32,
            back_index_count: self.back.indices.len() as u32,
            front_centroid: self.front.centroid(),
            back_centroid: self.back.centroid(),
        })
    }

    pub fn copy_piece_buffers(
        piece: &MeshPiece,
        out_vertices: &mut [CrushVec3],
        out_indices: &mut [u32],
    ) -> Result<(), &'static str> {
        if out_vertices.len() < piece.vertices.len() || out_indices.len() < piece.indices.len() {
            return Err("Caller output buffer is smaller than sliced mesh piece.");
        }
        out_vertices[..piece.vertices.len()].copy_from_slice(&piece.vertices);
        out_indices[..piece.indices.len()].copy_from_slice(&piece.indices);
        Ok(())
    }
}

fn signed_distance(point: CrushVec3, origin: CrushVec3, unit_normal: CrushVec3) -> f32 {
    (point - origin).dot(unit_normal)
}

fn intersect_segment_plane(
    a: CrushVec3,
    b: CrushVec3,
    dist_a: f32,
    dist_b: f32,
) -> CrushVec3 {
    let denom = dist_a - dist_b;
    if denom.abs() < PLANE_EPSILON {
        return a;
    }
    let t = (dist_a / denom).clamp(0.0, 1.0);
    a + (b - a) * t
}

fn split_triangle(
    v0: CrushVec3,
    v1: CrushVec3,
    v2: CrushVec3,
    origin: CrushVec3,
    normal: CrushVec3,
    front: &mut MeshPiece,
    back: &mut MeshPiece,
) {
    let pts = [v0, v1, v2];
    let dists = [
        signed_distance(v0, origin, normal),
        signed_distance(v1, origin, normal),
        signed_distance(v2, origin, normal),
    ];

    let mut front_poly = Vec::with_capacity(4);
    let mut back_poly = Vec::with_capacity(4);

    for i in 0..3 {
        let next = (i + 1) % 3;
        let a = pts[i];
        let b = pts[next];
        let da = dists[i];
        let db = dists[next];

        let a_front = da >= -PLANE_EPSILON;
        let a_back = da <= PLANE_EPSILON;
        let b_front = db >= -PLANE_EPSILON;

        if a_front {
            front_poly.push(a);
        }
        if a_back {
            back_poly.push(a);
        }

        // Edge strictly crosses the plane when signs are strictly opposite.
        if (da > PLANE_EPSILON && db < -PLANE_EPSILON)
            || (da < -PLANE_EPSILON && db > PLANE_EPSILON)
            || (a_front != b_front && da.abs() > PLANE_EPSILON && db.abs() > PLANE_EPSILON)
        {
            let hit = intersect_segment_plane(a, b, da, db);
            front_poly.push(hit);
            back_poly.push(hit);
        }
    }

    emit_convex_fan(&front_poly, front);
    emit_convex_fan(&back_poly, back);
}

fn emit_convex_fan(polygon: &[CrushVec3], target: &mut MeshPiece) {
    if polygon.len() < 3 {
        return;
    }
    let anchor = polygon[0];
    for i in 1..(polygon.len() - 1) {
        target.push_triangle(anchor, polygon[i], polygon[i + 1]);
    }
}

#[cfg(test)]
mod tests {
    use super::{CrushVec3, FractureContext};

    fn unit_cube_mesh() -> (Vec<CrushVec3>, Vec<u32>) {
        let vertices = vec![
            CrushVec3 { x: -1.0, y: -1.0, z: -1.0 },
            CrushVec3 { x: 1.0, y: -1.0, z: -1.0 },
            CrushVec3 { x: 1.0, y: 1.0, z: -1.0 },
            CrushVec3 { x: -1.0, y: 1.0, z: -1.0 },
            CrushVec3 { x: -1.0, y: -1.0, z: 1.0 },
            CrushVec3 { x: 1.0, y: -1.0, z: 1.0 },
            CrushVec3 { x: 1.0, y: 1.0, z: 1.0 },
            CrushVec3 { x: -1.0, y: 1.0, z: 1.0 },
        ];
        let indices = vec![
            0, 2, 1, 0, 3, 2, // back
            4, 5, 6, 4, 6, 7, // front
            0, 1, 5, 0, 5, 4, // bottom
            2, 3, 7, 2, 7, 6, // top
            0, 4, 7, 0, 7, 3, // left
            1, 2, 6, 1, 6, 5, // right
        ];
        (vertices, indices)
    }

    #[test]
    fn slices_unit_cube_into_two_halves() {
        let (verts, indices) = unit_cube_mesh();
        let mut ctx = FractureContext::default();
        ctx.set_input_mesh(&verts, &indices).unwrap();

        let summary = ctx
            .slice_by_plane(
                CrushVec3::ZERO,
                CrushVec3 { x: 0.0, y: 1.0, z: 0.0 },
            )
            .unwrap();

        assert!(summary.front_index_count > 0);
        assert!(summary.back_index_count > 0);
        assert!(summary.front_centroid.y > 0.0);
        assert!(summary.back_centroid.y < 0.0);
    }

    #[test]
    fn rejects_degenerate_plane_normal() {
        let mut ctx = FractureContext::default();
        let err = ctx.slice_by_plane(CrushVec3::ZERO, CrushVec3::ZERO).unwrap_err();
        assert!(err.contains("normal"));
    }
}
