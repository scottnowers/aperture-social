# Sourced by build-image.sh and deploy.sh.

# The pages' image for a given API image: the last "-api" becomes "-web".
web_image() {
    case "$1" in
        *-api*) printf '%s-web%s\n' "${1%-api*}" "${1##*-api}" ;;
        *) echo "The API image reference must contain \"-api\" (got $1)" >&2; return 1 ;;
    esac
}
