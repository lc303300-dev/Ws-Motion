import {resolve} from 'node:path'
export const allowed = [
  'get_job','get_queue','list_jobs','wait_for_job','whoami','job_updates',
  'imagine','submit_imagine','submit_architecture','download_job',
  'inspect_uploads','upload_images','verify_uploads','attachment_status','attachment_screenshot','clear_attachments'
]
export const environment = {
  // Slipway also gates paid generation here. app.mjs restricts the exposed tools.
  MIDJOURNEY_READ_ONLY:'0', MIDJOURNEY_ALLOW_DESTRUCTIVE:'1', MIDJOURNEY_CONFIRM:'model',
  MIDJOURNEY_DEFAULT_VERSION:'9', MIDJOURNEY_DEFAULT_SPEED:'fast',
  MIDJOURNEY_CHROME_LAUNCH:'0', MIDJOURNEY_REFRESH_VIEW:'0',
  MIDJOURNEY_CHROME_PROFILE:resolve('.local/chrome-profile'),
  MIDJOURNEY_DOWNLOAD_DIR:resolve('outputs'), MIDJOURNEY_AUDIT_LOG:resolve('logs/changes.jsonl')
}
