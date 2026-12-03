/**
 * MediaToPhotos.gs
 *
 * Zoekt alle .mp4-bestanden in Google Drive die NIET in de map "Google Foto's"
 * (of een submap daarvan) staan en verplaatst ze naar die map.
 *
 * CONFIG:
 *   - PHOTOS_FOLDER_NAME:   naam van de map Google Foto's (case-insensitief).
 *                           Bijv. "Google Photos" indien anders ingesteld.
 *   - DELETE_FROM_DRIVE:     NEE (standaard) -- bestanden worden alleen verplaatst;
 *                            niets wordt verwijderd. TRUE = expliciete opt-in:
 *                            verplaatste bestanden verwijderen (geen standaard,
 *                            geen problemen tenzij de gebruiker het aanduidt).
 *   - BATCH_SIZE:            max aantal bestanden per run (Apps Script 6-minuten limit).
 *
 * SETUP:
 *   1. Apps Script-editor: Resources -> Advanced Google services -> Drive API -> ON
 *   2. Google Cloud Console: APIs & Services -> Library -> Drive API -> enabled
 *   3. Run moveMp4ToGooglePhotos() handmatig en controleer het Uitvoeringslogboek.
 */

// Required Apps Script globals
/* global DriveApp, Drive, Logger */

// --- CONFIG ---

const CONFIG = {
  /** Naam van de map "Google Foto's" (case-insensitief). Bijv. "Google Photos" indien anders ingesteld. */
  PHOTOS_FOLDER_NAME: "Google Foto's",

  /** NEE (standaard): bestanden worden alleen verplaatst, niets verwijderd. TRUE = expliciete verwijderopt-in. */
  DELETE_FROM_DRIVE: false,

  /** Max bestanden per run (voorkomt Apps Script 6-minuten timeout). */
  BATCH_SIZE: 200,
};

// --- HELPERS ---

function log_(msg) {
  Logger.log(msg);
}

/**
 * Vindt de map "Google Foto's" (DriveApp.getFoldersByName) en aanmaken indien ontbreekt.
 * @returns {Folder} de map Google Foto's
 */
function getPhotosFolder_() {
  const iterator = DriveApp.getFoldersByName(CONFIG.PHOTOS_FOLDER_NAME);
  if (iterator.hasNext()) return iterator.next();
  log_(`[INFO] Map "${CONFIG.PHOTOS_FOLDER_NAME}" niet gevonden -- aanmaken.`);
  return DriveApp.createFolder(CONFIG.PHOTOS_FOLDER_NAME);
}

/**
 * Walkt de mapancestors (recursief) en controleert of een van ze "Google Foto's" is.
 * Bescherming tegen een dieptelimiet voor bomen die als illegaal lopen.
 * @param {Folder} folder map naar bovenlopen
 * @param {string} wanted gewenste mapnaam (lokaal lowercase)
 * @param {number} depth huidige diepte (standaard 0)
 * @returns {boolean} true indien een ancestor heet "Google Foto's"
 */
function isFolderInPhotos_(folder, wanted, depth) {
  depth = depth || 0;
  if (depth > 50) return false;
  if (folder.getName().toLowerCase() === wanted) return true;
  const parents = folder.getParents();
  while (parents.hasNext()) {
    if (isFolderInPhotos_(parents.next(), wanted, depth + 1)) return true;
  }
  return false;
}

/**
 * Checkt of een bestand in scope van de map "Google Foto's" (of een submap) staat.
 * @param {File} file het Drive bestand
 * @returns {boolean}
 */
function isInPhotosFolder_(file) {
  const wanted = CONFIG.PHOTOS_FOLDER_NAME.toLowerCase();
  const parents = file.getParents();
  while (parents.hasNext()) {
    if (isFolderInPhotos_(parents.next(), wanted)) return true;
  }
  return false;
}

/**
 * Verplaatst een bestand naar de map Google Foto's.
 * DriveApp heeft geen move(); de Advanced Drive API met `parents` verplaatst het bestand.
 * Als CONFIG.DELETE_FROM_DRIVE = true, verwijdert het script het bestand expliciet
 * na de verplaatsing (standaard false -- niets verwijderd).
 * @param {File} file het Drive bestand
 * @param {Folder} photosFolder de map Google Foto's
 * @returns {boolean} true indien verplaatst (of verwijderd als DELETE_FROM_DRIVE=true)
 */
function moveToPhotosFolder_(file, photosFolder) {
  const name = file.getName();
  try {
    Drive.Files.update({ parents: [photosFolder.getId()] }, file.getId(), { fields: "id,name,mimeType" });
    if (CONFIG.DELETE_FROM_DRIVE) {
      Drive.Files.delete(file.getId());
      log_(`[DELETE] Verwijderd (DELETE_FROM_DRIVE=true): ${name}`);
    } else {
      log_(`[VERPLAATST] ${name} -> ${photosFolder.getName()}`);
    }
    return true;
  } catch (err) {
    log_(`[FOUT] Kan verplaatsen: ${name} -> ${err}`);
    return false;
  }
}

// --- ENTRY POINT ---

/**
 * Zoekt alle .mp4-bestanden die niet in "Google Foto's" staan en verplaatst ze naar die map.
 * Handmatig triggeren in het Apps Script-editor.
 * @returns {number} aantal verplaatste (of verwijderde) bestanden
 */
function moveMp4ToGooglePhotos() {
  const target = CONFIG.PHOTOS_FOLDER_NAME;
  log_(`[START] Zoeken naar mp4-bestanden buiten "${target}"...`);

  const photosFolder = getPhotosFolder_();
  log_(`[INFO] Map "${target}" (ID: ${photosFolder.getId()})`);

  const files = DriveApp.searchFiles("mimeType = 'video/mp4' and trashed = false");

  let moved = 0;
  let checked = 0;

  while (files.hasNext() && checked < CONFIG.BATCH_SIZE) {
    const file = files.next();
    checked++;
    if (isInPhotosFolder_(file)) continue;
    if (moveToPhotosFolder_(file, photosFolder)) moved++;
  }

  log_(`[KLAAR] ${moved}/${checked} bestand(en) verplaatst naar "${target}"` +
       (CONFIG.DELETE_FROM_DRIVE ? " (DELETE_FROM_DRIVE=true)" : ""));
  return moved;
}