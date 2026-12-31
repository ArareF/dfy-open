'use strict';
// 连着它，服务就知道窗口还开着。程序改了它就刷新页面。
// 单独放一个文件：board.js 写坏的时候也还能刷新
{
    let seen;
    new EventSource('/api/alive').onmessage = e => {
        seen ??= e.data;
        // 手上有没存完的就等一等，下一秒再看
        if (e.data !== seen && !window.busy?.())
            location.reload();
    };
}
