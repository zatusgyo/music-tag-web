import base64
import os

from component import music_tag
from mutagen.flac import VCFLACDict
from mutagen.id3 import TXXX, ID3

from applications.task.models import Task
from applications.utils.constant_template import ConstantTemplate
from applications.utils.send import send

# 本地维护版新增的写入策略开关：默认保护已整理好的标签
# MTAG_SAFE_FILL=0           允许平台数据覆盖已有文本字段（默认 1：只补空，不动已有内容）
# MTAG_OVERWRITE_COVER=1     用音乐平台封面覆盖本地已有封面（默认保留）
# MTAG_OVERWRITE_LYRICS=1    用音乐平台歌词覆盖本地已有歌词（默认保留）
# MTAG_DERIVE_ALBUMARTIST=0  关闭“专辑艺人缺失时按单艺人推断”（默认开启）
SAFE_FILL = os.getenv("MTAG_SAFE_FILL", "1") == "1"
OVERWRITE_COVER = os.getenv("MTAG_OVERWRITE_COVER", "0") == "1"
OVERWRITE_LYRICS = os.getenv("MTAG_OVERWRITE_LYRICS", "0") == "1"
DERIVE_ALBUMARTIST = os.getenv("MTAG_DERIVE_ALBUMARTIST", "1") == "1"

TEXT_FIELDS = ("title", "artist", "album", "albumartist", "year", "comment")


def current_value(f, key):
    try:
        value = f[key].value
    except Exception:
        return ""
    if value is None:
        return ""
    return str(value).strip()



def has_artwork(f):
    try:
        return bool(f["artwork"].values)
    except Exception:
        return False


def update_music_info(music_id3_info, is_raw_thumbnail=False):
    for each in music_id3_info:
        f = music_tag.load_file(each["file_full_path"])
        save_music(f, each, is_raw_thumbnail)
        parent_path = os.path.dirname(each["file_full_path"])
        filename = os.path.basename(each["file_full_path"])
        Task.objects.update_or_create(full_path=each["file_full_path"], defaults={
            "state": "success",
            "parent_path": parent_path,
            "filename": filename
        })


def save_music(f, each, is_raw_thumbnail):
    from applications.task.services.music_ids import MusicIDS

    base_filename = ".".join(os.path.basename(f.filename).split(".")[:-1])
    file_ext = os.path.basename(f.filename).split(".")[-1]

    var_dict = MusicIDS(file=f).var_dict()
    if SAFE_FILL:
        # 只补空字段：本地已有内容的文本字段一律不动，避免覆盖手工整理结果
        for field in TEXT_FIELDS:
            if each.get(field) and current_value(f, field):
                each[field] = None
    if each.get("title", None):
        if "${" in each["title"]:
            f["title"] = ConstantTemplate(each["title"]).resolve_data(var_dict)
        else:
            f["title"] = each["title"]
    if each.get("artist", None) is not None:
        if "${" in each["artist"]:
            artist = ConstantTemplate(each["artist"]).resolve_data(var_dict)
        else:
            artist = each["artist"]
        artists = artist.split(",")
        f.set("artist", artists)
    if each.get("album", None) is not None:
        if "${" in each["album"]:
            f["album"] = ConstantTemplate(each["album"]).resolve_data(var_dict)
        else:
            f["album"] = each["album"]
    if each.get("albumartist", None):
        if "${" in each["albumartist"]:
            f["albumartist"] = ConstantTemplate(each["albumartist"]).resolve_data(var_dict)
        else:
            f["albumartist"] = each["albumartist"]
    elif DERIVE_ALBUMARTIST:
        # 网易云等源不返回专辑艺人：本地为空时用单艺人推断，避免整库 albumartist 缺失
        try:
            current_aa = f["albumartist"].value
        except Exception:
            current_aa = ""
        if not current_aa:
            artist_value = each.get("artist") or current_value(f, "artist")
            if artist_value and "," not in artist_value and "&" not in artist_value:
                f["albumartist"] = artist_value
    if each.get("discnumber", None):
        if "${" in each["discnumber"]:
            f["discnumber"] = ConstantTemplate(each["discnumber"]).resolve_data(var_dict)
        else:
            try:
                f["discnumber"] = int(each["discnumber"].split("/")[0].strip())
            except:
                f["discnumber"] = 0
    if each.get("tracknumber", None):
        if "${" in each["tracknumber"]:
            f["tracknumber"] = ConstantTemplate(each["tracknumber"]).resolve_data(var_dict)
        else:
            try:
                f["tracknumber"] = int(each["tracknumber"].split("/")[0].strip())
            except:
                f["tracknumber"] = 0
    if each.get("genre", None):
        f["genre"] = each["genre"]
    if each.get("year", None):
        f["year"] = each["year"]
    if each.get("lyrics", None):
        current_lyrics = ""
        try:
            current_lyrics = f["lyrics"].value or ""
        except Exception:
            current_lyrics = ""
        if current_lyrics and not OVERWRITE_LYRICS:
            # 本地已有歌词（多半是手改过的），默认不覆盖
            pass
        else:
            f["lyrics"] = each["lyrics"]
            if each.get("is_save_lyrics_file", False):
                lyrics_file_path = f"{os.path.dirname(each['file_full_path'])}/{base_filename}.lrc"
                with open(lyrics_file_path, "w", encoding="utf-8") as f_lyc:
                    f_lyc.write(each["lyrics"])
    else:
        if each.get("lyrics") is not None:
            f.remove_tag("lyrics")
        if each.get("is_save_lyrics_file", False):
            lyrics_file_path = f"{os.path.dirname(each['file_full_path'])}/cover-{base_filename}.lrc"
            if not os.path.exists(lyrics_file_path):
                with open(lyrics_file_path, "w", encoding="utf-8") as f_lyc2:
                    f_lyc2.write(f["lyrics"].value)
    if each.get("comment", None):
        f["comment"] = each["comment"]
    if each.get("album_img", None):
        if has_artwork(f) and not OVERWRITE_COVER:
            # 本地已有封面：默认保留，不用平台图（通常分辨率更低）覆盖
            pass
        else:
            try:
                img_content = None
                if each["album_img"].startswith("http"):
                    img_data = send().GET(each["album_img"])
                    if img_data.status_code == 200:
                        img_content = img_data.content
                else:
                    img_content = base64.b64decode(each["album_img"])
                if img_content:
                    f['artwork'] = img_content
                    if each.get("is_save_album_cover", False):
                        format_str = f['artwork'].value.format
                        album_cover_path = f"{os.path.dirname(each['file_full_path'])}/cover-{f['album']}.{format_str}"
                        if os.path.exists(album_cover_path):
                            os.remove(album_cover_path)
                        if not os.path.exists(album_cover_path):
                            with open(album_cover_path, "wb") as f_img:
                                f_img.write(img_content)
                    if len(img_content) / 1024 / 1024 > 5:
                        f['artwork'] = f['artwork'].first.raw_thumbnail([2048, 2048])
                    if is_raw_thumbnail:
                        f['artwork'] = f['artwork'].first.raw_thumbnail([2048, 2048])
            except Exception as e:
                print(e)
                pass
    else:
        if each.get("is_save_album_cover", False):
            format_str = f['artwork'].value.format
            album_cover_path = f"{os.path.dirname(each['file_full_path'])}/cover-{f['album']}.{format_str}"
            if not os.path.exists(album_cover_path):
                with open(album_cover_path, "wb") as f_img:
                    f_img.write(f['artwork'].value.raw)
    if each.get("album_type", None):
        if isinstance(f.mfile.tags, VCFLACDict):
            f.mfile.tags["RELEASETYPE"] = each["album_type"]
        elif isinstance(f.mfile.tags, ID3):
            f.mfile.tags["MusicBrainz Album Type"] = TXXX(encoding=3,
                                                          desc="MusicBrainz Album Type",
                                                          text=each["album_type"])
        else:
            raise Exception("未知的音乐文件类型")
    if each.get("language", None):
        if isinstance(f.mfile.tags, VCFLACDict):
            f.mfile.tags["LANGUAGE"] = each["language"]
        elif isinstance(f.mfile.tags, ID3):
            f.mfile.tags["LANGUAGE"] = TXXX(encoding=3,
                                            desc="LANGUAGE",
                                            text=each["language"])
        else:
            f.mfile.tags["LANGUAGE"] = each["language"]
    f.save()
    # 重命名文件名称
    if each.get("filename", None):
        if "${" in each["filename"]:
            each["filename"] = ConstantTemplate(each["filename"]).resolve_data(var_dict)
        if not each["filename"].endswith(file_ext):
            each["filename"] = f"{each['filename']}.{file_ext}"
        parent_path = os.path.dirname(each["file_full_path"])
        if each["file_full_path"] != f"{parent_path}/{each['filename']}":
            os.rename(each["file_full_path"], f"{parent_path}/{each['filename']}")
