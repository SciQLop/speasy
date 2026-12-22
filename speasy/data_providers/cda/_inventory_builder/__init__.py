import os
import re
import shutil
import tarfile
import time
from glob import glob
from tempfile import TemporaryDirectory

from speasy.core import http, any_files
from ._cdf_masters_parser import update_tree
from ._xml_catalogs_parser import load_xml_catalog
from ....config import cdaweb as cda_cfg
from ....core.cache import request_locker
from ....core.index import index
from ....core.inventory.indexes import SpeasyIndex, to_dict, from_dict

_MASTERS_CDF_PATH = f"{cda_cfg.inventory_data_path()}/masters_cdf/"

_DOWNLOADING = "downloading-"

_CDAWEB_INVENTORY_ = "cdaweb-inventory"
# The tree and the versions of the files it was built from, in one entry so that they always match.
_CDAWEB_INVENTORY_BUILD_ = "build_v3"
_KEYS_UP_TO_1_11_0 = ("tree_v2", "masters-last-modified", "last_modified_xml")

# Downloading the masters (over 500 MB) and parsing them takes minutes.
_BUILD_TIMEOUT = 600
_MASTERS_MIN_AGE = 24 * 3600


def _masters_folder(version: str) -> str:
    """Where the masters of one version are. Never modified once it exists, so that another process, or a build that
    outlived its lock, can read it safely."""
    return os.path.join(_MASTERS_CDF_PATH, re.sub(r"[^A-Za-z0-9]+", "_", version))


def _download_masters(masters_url: str, version: str) -> str:
    folder = _masters_folder(version)
    if os.path.isdir(folder):
        return folder
    os.makedirs(_MASTERS_CDF_PATH, exist_ok=True)
    with TemporaryDirectory(dir=_MASTERS_CDF_PATH, prefix=_DOWNLOADING) as tmp_path:
        with open(f"{tmp_path}/masters.tar", 'wb') as master_archive:
            master_archive.write(any_files.any_loc_open(masters_url).read())
        with tarfile.open(f"{tmp_path}/masters.tar") as tar:
            tar.extractall(f"{tmp_path}/masters")
        os.utime(f"{tmp_path}/masters")  # extracting may have set the archive's date
        try:
            os.rename(f"{tmp_path}/masters", folder)
        except OSError:
            if not os.path.isdir(folder):  # else another process was faster
                raise
    return folder


def _delete_old_masters(current_folder: str):
    """Recent ones are kept: a build that outlived its lock may still read them."""
    for path in glob(os.path.join(_MASTERS_CDF_PATH, "*")):
        if os.path.isdir(path) and path != current_folder and time.time() - os.path.getmtime(path) > _MASTERS_MIN_AGE:
            shutil.rmtree(path, ignore_errors=True)


def _delete_files_up_to_1_11_0():
    """The masters used to be directly in the folder. The matching index entries go first: an older Speasy would
    otherwise take the masters for up to date, and build an inventory without them."""
    masters = glob(os.path.join(_MASTERS_CDF_PATH, "*.cdf"))
    if masters:
        for key in _KEYS_UP_TO_1_11_0:
            index.pop(_CDAWEB_INVENTORY_, key)
        for path in masters:
            os.remove(path)


def _last_modified(url: str) -> str:
    return http.head(url).headers['last-modified']


def _build_tree(root: SpeasyIndex, xml_catalog_url: str, masters_folder: str) -> SpeasyIndex:
    with TemporaryDirectory() as tmp_path:
        with open(f"{tmp_path}/all.xml", 'w') as f:
            f.write(http.get(xml_catalog_url).text)
        root = load_xml_catalog(xml_file_path=f"{tmp_path}/all.xml", root=root)
    update_tree(root=root, master_cdf_dir=masters_folder)
    return root


def build_inventory(root: SpeasyIndex = None, xml_catalog_url: str = "https://spdf.gsfc.nasa.gov/pub/catalogs/all.xml",
                    masters_url: str = "https://spdf.gsfc.nasa.gov/pub/software/cdawlib/0MASTERS/master.tar"):
    # One process builds, the others wait and load what it built.
    with request_locker("cdaweb-inventory-build", timeout=_BUILD_TIMEOUT):
        versions = {"xml": _last_modified(xml_catalog_url), "masters": _last_modified(masters_url)}
        saved = index.get(_CDAWEB_INVENTORY_, _CDAWEB_INVENTORY_BUILD_)
        if saved is not None and saved["versions"] == versions:
            root.__dict__ = from_dict(saved["tree"], version=2).__dict__
            return root
        masters_folder = _download_masters(masters_url, versions["masters"])
        root = _build_tree(root, xml_catalog_url, masters_folder)
        index.set(_CDAWEB_INVENTORY_, _CDAWEB_INVENTORY_BUILD_, {"versions": versions, "tree": to_dict(root, version=2)})
        _delete_old_masters(masters_folder)
        _delete_files_up_to_1_11_0()
        return root
