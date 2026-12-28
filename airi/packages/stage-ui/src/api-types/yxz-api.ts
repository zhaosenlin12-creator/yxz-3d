/* eslint-disable */
// 自动生成，请勿手改：python desktop/gen-api-types.py
// 来源：FastAPI app.openapi() -> components.schemas

export interface BambuSetReq {
  path: string
}

export interface Body_attach_scene_asset_api_scenes__scene_id__asset_post {
  asset: string
}

export interface Body_create_scene_api_scenes_post {
  title?: string
  captures: string[]
}

export interface Body_import_scene_asset_api_scenes_import_post {
  asset: string
  title?: string
}

export interface Body_save_edited_model_api_session__sid__edited_model_put {
  stl: string
  obj: string
  glb: string
}

export interface Body_upload_image_api_upload_image_post {
  image: string
  source?: string
  prompt?: string
}

export interface Body_upload_project_media_api_projects__project_id__media_post {
  image: string
}

export interface EdgeTtsReq {
  text: string
  voice?: string | null
  rate?: string | null
  pitch?: string | null
  volume?: string | null
}

export interface FromImageReq {
  image: string
  svg?: string | null
  prompt?: string
  source?: string
}

export interface HTTPValidationError {
  detail?: ValidationError[]
}

export interface LaserBackgroundReq {
  description: string
  name?: string | null
  side?: string
}

export interface LaserCardReq {
  name?: string
  title?: string
  unit?: string
  contact?: string
  slogan?: string
  theme?: string
  accent?: string
  bg_style?: string
  note?: string
  back_template?: string
  front_template?: string
  back_caption?: string
  back_title?: string
  back_subtitle?: string
  session_id?: string | null
  artwork_session_id?: string | null
  artwork_image_index?: number
}

export interface LaserDesignReq {
  description: string
  theme?: string
  accent?: string
}

export interface PreviewsFromImageReq {
  session_id: string
  prompt: string
  n?: number
  prefer?: string
}

export interface PreviewsReq {
  prompt: string
  n?: number
  seed?: number
  prefer?: string
  session_id?: string
  include_b64?: boolean
}

export interface PreviewsV2Req {
  prompt: string
  n?: number
  seed?: number
  prefer?: string
  session_id?: string
  include_b64?: boolean
}

export interface PrintReq {
  session_id: string
  seed?: number | null
}

export interface PromptPolishReq {
  text: string
}

export interface ProviderChainReq {
  capability: string
  providers?: string[]
}

export interface ProviderKeysReq {
  entries?: Record<string, unknown>
  encrypt?: boolean | null
}

export interface ProviderPickReq {
  capability: string
  provider: string
  model?: string
  base_url?: string
}

export interface ProviderPresetReq {
  preset: string
}

export interface ProviderPresetSaveReq {
  name?: string
}

export interface RefineReq {
  session_id: string
  instruction: string
  image_index?: number
  image?: string | null
}

export interface SessionForkReq {
  image_index?: number
}

export interface SoftwareOpenReq {
  software_id: string
  session_id?: string
  fmt?: string
  image_index?: number
  path?: string
}

export interface SoftwarePathReq {
  software_id: string
  path: string
}

export interface ThinkReq {
  prompt: string
  n?: number
}

export interface ThreeDBuildReq {
  session_id: string
  image_index?: number
  custom_image?: string | null
  source_png?: string | null
  target_height_mm?: number
  face_limit?: number | null
  texture_quality?: string
  texture?: boolean | null
}

export interface ThreeDCartoonReq {
  session_id: string
  image_index?: number
  custom_image?: string | null
  layers?: number
  layer_step_mm?: number
  base_mm?: number
  target_side?: number
  back_scale?: number
  back_thickness_mm?: number
  keychain_hole?: boolean
  keychain_diameter_mm?: number
  thickness_mm?: number
  max_depth_mm?: number
  smooth_sigma?: number
  dome_sigma?: number
  base_disk_mm?: number
  base_disk_scale?: number
  edge_falloff_mm?: number
}

export interface ThreeDHYCloudReq {
  session_id: string
  image_index?: number
  target_height_mm?: number
  model?: string
  enable_pbr?: boolean
  face_count?: number
  source_png?: string | null
}

export interface ThreeDHYReq {
  session_id: string
  image_index?: number
  steps?: number
  octree?: number
}

export interface ThreeDMultiReq {
  session_id: string
  image_index?: number
  seeds?: number[]
}

export interface ThreeDReq {
  session_id: string
  image_index?: number
  source_png?: string | null
}

export interface ThreeDTripoReq {
  session_id: string
  image_index?: number
  target_height_mm?: number
  model_version?: string
  texture_quality?: string
  face_limit?: number | null
  texture?: boolean | null
  source_png?: string | null
}

export interface ThreeDV2Req {
  session_id: string
  image_index?: number
  views?: number
  source_png?: string | null
}

export interface ValidationError {
  loc: string | number[]
  msg: string
  type: string
}

export interface VoicePackInstallReq {
  path?: string
}
