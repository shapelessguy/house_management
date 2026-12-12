"""Each user's bin of Images: `Images/<user>/.bin`, the same as Documents'
(doc_bin.py, Bin): what is deleted from a user's folder -- by them, or by
someone they let manage a folder of theirs -- goes to their bin, and only
they see it, put it back or delete it for good. A folder's rule file
(folder_access SIDE) and its thumbnail choices go and come back with it.

Hidden from the Images listings (movie_prep.SERVER_FILES) and not to be
opened by path (folder_access.access).
"""
from api.services.doc_bin import IMAGES, BinError  # noqa: F401  (BinError: the router's)

AREA = ":images"

to_bin, listing, restore, delete, empty = IMAGES.to_bin, IMAGES.listing, IMAGES.restore, IMAGES.delete, IMAGES.empty
purge_old, start_purge = IMAGES.purge_old, IMAGES.start_purge
